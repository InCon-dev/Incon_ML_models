"""Fine-tune and evaluate the T2G model on one dataset."""
from __future__ import annotations

import copy
import json
import logging
import math
import os
import random
from pathlib import Path
from typing import Dict, Tuple

import numpy as np
import torch
import yaml
from torch.utils.data import DataLoader
from tqdm import tqdm

from ..datasets import DatasetSpec, get_dataset
from .data import T2GDataset
from .metrics import score
from .model import generate, load_tokenizer, write_meta

logger = logging.getLogger(__name__)


def load_config(path: str | Path) -> dict:
    """Read a YAML config, expanding ${ENV_VARS} in string values."""
    def expand(x):
        if isinstance(x, dict):
            return {k: expand(v) for k, v in x.items()}
        if isinstance(x, list):
            return [expand(v) for v in x]
        return os.path.expandvars(x) if isinstance(x, str) else x

    os.environ.setdefault("SIGNSPARK_T2G_DIR", "checkpoints")
    with open(path, encoding="utf-8") as f:
        return expand(yaml.safe_load(f))


def _seed_all(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)


def _build_model(cfg: dict):
    from transformers import MBartForConditionalGeneration

    model = MBartForConditionalGeneration.from_pretrained(cfg["base_model"])
    lora = cfg["training"].get("lora", {})
    if lora.get("enabled", False):
        from peft import LoraConfig, TaskType, get_peft_model

        model = get_peft_model(model, LoraConfig(
            r=lora.get("r", 8),
            lora_alpha=lora.get("alpha", 16),
            lora_dropout=lora.get("dropout", 0.1),
            target_modules=["q_proj", "v_proj", "k_proj", "out_proj", "fc1", "fc2"],
            bias="none",
            task_type=TaskType.SEQ_2_SEQ_LM,
        ))
        model.print_trainable_parameters()
    if cfg["training"].get("gradient_checkpointing", True):
        model.gradient_checkpointing_enable()
    return model


def _save(model, tokenizer, spec: DatasetSpec, out_dir: Path, **meta) -> None:
    """Save a plain HF export; LoRA adapters are merged so inference needs no peft."""
    out_dir.mkdir(parents=True, exist_ok=True)
    to_save = model
    if hasattr(model, "merge_and_unload"):
        to_save = copy.deepcopy(model).merge_and_unload()
    to_save.save_pretrained(str(out_dir))
    tokenizer.save_pretrained(str(out_dir))
    write_meta(out_dir, spec, **meta)


def evaluate(model, tokenizer, dataset: T2GDataset, device, gen_cfg: dict, batch_size: int) -> Tuple[Dict[str, float], list]:
    ids = [p[0] for p in dataset.pairs]
    texts = [p[1] for p in dataset.pairs]
    refs = [p[2] for p in dataset.pairs]
    hyps = generate(model, tokenizer, dataset.spec, texts, device, batch_size=batch_size, **gen_cfg)
    return score(refs, hyps), list(zip(ids, refs, hyps))


def write_hypotheses(path: Path, rows) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for cid, ref, hyp in rows:
            f.write(json.dumps({"id": cid, "ref": ref, "hyp": hyp}, ensure_ascii=False) + "\n")


def train(cfg: dict, data_root: str | Path, out_dir: str | Path, device: str | None = None) -> Path:
    """Train, keep the best dev BLEU-4 model in <out_dir>/best, then score it on dev and test."""
    spec = get_dataset(cfg["dataset"])
    tcfg = cfg["training"]
    # PyYAML reads `5e-6` (no decimal point) as a string.
    for key in ("lr", "min_lr", "weight_decay", "clip_grad", "label_smoothing"):
        if key in tcfg and tcfg[key] is not None:
            tcfg[key] = float(tcfg[key])
    gen_cfg = cfg.get("generation", {"num_beams": 4, "max_new_tokens": 150})
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "config.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False, allow_unicode=True))
    _seed_all(tcfg.get("seed", 0))
    device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))

    tokenizer = load_tokenizer(cfg["base_model"], spec)
    train_set = T2GDataset(spec, data_root, "train", tokenizer)
    dev_set = T2GDataset(spec, data_root, "dev", tokenizer)
    logger.info("train %d | dev %d pairs", len(train_set), len(dev_set))
    loader = DataLoader(train_set, batch_size=tcfg["batch_size"], shuffle=True, drop_last=True,
                        num_workers=tcfg.get("num_workers", 4), collate_fn=train_set.collate)

    model = _build_model(cfg).to(device)
    params = [p for p in model.parameters() if p.requires_grad]
    optimizer = torch.optim.AdamW(params, lr=tcfg["lr"], weight_decay=tcfg.get("weight_decay", 0.0))
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=tcfg["epochs"], eta_min=tcfg.get("min_lr", 1e-8))
    # Same objective as the paper model: label-smoothed CE over the gloss tokens.
    criterion = torch.nn.CrossEntropyLoss(ignore_index=tokenizer.pad_token_id, label_smoothing=tcfg.get("label_smoothing", 0.2))

    best_bleu, log_path = -math.inf, out_dir / "log.jsonl"
    for epoch in range(tcfg["epochs"]):
        model.train()
        total, steps = 0.0, 0
        for _, enc in tqdm(loader, desc=f"epoch {epoch}", leave=False):
            enc = enc.to(device)
            logits = model(**enc).logits
            loss = criterion(logits.reshape(-1, logits.size(-1)), enc["labels"].reshape(-1))
            optimizer.zero_grad()
            loss.backward()
            if tcfg.get("clip_grad"):
                torch.nn.utils.clip_grad_norm_(params, tcfg["clip_grad"])
            optimizer.step()
            total, steps = total + loss.item(), steps + 1
        scheduler.step()

        dev_scores, _ = evaluate(model, tokenizer, dev_set, device, gen_cfg, tcfg.get("eval_batch_size", 32))
        row = {"epoch": epoch, "train_loss": total / max(steps, 1), "lr": scheduler.get_last_lr()[0],
               **{f"dev_{k}": v for k, v in dev_scores.items()}}
        logger.info(json.dumps(row))
        with open(log_path, "a") as f:
            f.write(json.dumps(row) + "\n")
        if dev_scores["bleu4"] > best_bleu:
            best_bleu = dev_scores["bleu4"]
            _save(model, tokenizer, spec, out_dir / "best", epoch=epoch, dev_bleu4=best_bleu)

    test(out_dir / "best", data_root, out_dir, device=str(device), gen_cfg=gen_cfg)
    return out_dir / "best"


def test(model_dir: str | Path, data_root: str | Path, out_dir: str | Path | None = None,
         splits=("dev", "test"), device: str | None = None, gen_cfg: dict | None = None,
         batch_size: int = 32) -> Dict[str, Dict[str, float]]:
    """Score a T2G model directory; writes <split>_hyp.jsonl and scores.json to `out_dir`."""
    from .model import Text2Gloss

    gen_cfg = gen_cfg or {}
    t2g = Text2Gloss(model_dir, device=device, **gen_cfg)
    out_dir = Path(out_dir or model_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = {}
    for split in splits:
        ds = T2GDataset(t2g.spec, data_root, split, t2g.tokenizer)
        results[split], rows = evaluate(t2g.model, t2g.tokenizer, ds, t2g.device,
                                        {"num_beams": t2g.num_beams, "max_new_tokens": t2g.max_new_tokens}, batch_size)
        write_hypotheses(out_dir / f"{split}_hyp.jsonl", rows)
        logger.info("%s %s: %s", t2g.spec.name, split, json.dumps(results[split]))
    (out_dir / "scores.json").write_text(json.dumps(results, indent=2) + "\n")
    return results
