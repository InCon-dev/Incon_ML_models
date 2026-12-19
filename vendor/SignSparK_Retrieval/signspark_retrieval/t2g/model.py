"""Text-to-gloss model: a vocabulary-trimmed MBart fine-tuned per dataset.

A model directory is a plain Hugging Face export (config.json, model.safetensors,
sentencepiece.bpe.model, tokenizer files) plus `signspark_t2g.json`, which names
the dataset it was trained on.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional, Sequence

import torch

from ..datasets import DatasetSpec, get_dataset

META_FILE = "signspark_t2g.json"
PROMPT = "Translate {lang} Sentence to {lang} Sign Language Gloss: {text}\nGloss:"


def build_prompt(text: str, language: str) -> str:
    return PROMPT.format(lang=language, text=text)


def load_tokenizer(model_dir: str | Path, spec: DatasetSpec):
    from transformers import MBartTokenizer

    return MBartTokenizer.from_pretrained(str(model_dir), src_lang=spec.mbart_lang, tgt_lang=spec.mbart_lang)


def read_meta(model_dir: str | Path) -> dict:
    path = Path(model_dir) / META_FILE
    if not path.exists():
        raise FileNotFoundError(f"{path} missing; is {model_dir} a T2G model directory?")
    return json.loads(path.read_text())


def write_meta(model_dir: str | Path, spec: DatasetSpec, **extra) -> None:
    meta = {"dataset": spec.name, "mbart_lang": spec.mbart_lang, **extra}
    (Path(model_dir) / META_FILE).write_text(json.dumps(meta, indent=2) + "\n")


@torch.no_grad()
def generate(model, tokenizer, spec: DatasetSpec, sentences: Sequence[str], device,
             batch_size: int = 32, num_beams: int = 4, max_new_tokens: int = 150) -> List[str]:
    """Translate spoken-language sentences into gloss strings."""
    model.eval()
    start_id = tokenizer.convert_tokens_to_ids(spec.mbart_lang)
    out: List[str] = []
    for i in range(0, len(sentences), batch_size):
        prompts = [build_prompt(s, spec.language) for s in sentences[i:i + batch_size]]
        enc = tokenizer(prompts, return_tensors="pt", padding=True, truncation=True).to(device)
        ids = model.generate(
            input_ids=enc["input_ids"],
            attention_mask=enc["attention_mask"],
            decoder_start_token_id=start_id,
            num_beams=num_beams,
            max_new_tokens=max_new_tokens,
        )
        out.extend(t.strip() for t in tokenizer.batch_decode(ids, skip_special_tokens=True))
    return out


class Text2Gloss:
    """Load a released or trained T2G model directory and translate text to glosses."""

    def __init__(self, model_dir: str | Path, device: Optional[str] = None, num_beams: int = 4, max_new_tokens: int = 150):
        from transformers import MBartForConditionalGeneration

        self.spec = get_dataset(read_meta(model_dir)["dataset"])
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.tokenizer = load_tokenizer(model_dir, self.spec)
        self.model = MBartForConditionalGeneration.from_pretrained(str(model_dir)).to(self.device)
        self.num_beams = num_beams
        self.max_new_tokens = max_new_tokens

    def __call__(self, sentences: Sequence[str], batch_size: int = 32) -> List[str]:
        return generate(self.model, self.tokenizer, self.spec, list(sentences), self.device,
                        batch_size=batch_size, num_beams=self.num_beams, max_new_tokens=self.max_new_tokens)
