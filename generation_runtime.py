"""Local, offline loading for the pinned SignSparK research checkpoints."""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("WANDB_MODE", "disabled")
sys.path.insert(0, str(ROOT / "vendor" / "SignSparK"))

import torch
from torch import nn
from transformers import AutoConfig, AutoModel, AutoTokenizer
from signspark.unet_model import Wilor_UNET
from signspark.unet_model_large import precompute_freqs_cis

CHANNELS = {"hand": 90, "body": 60, "face": 56}


class LocalMultilingualCLIP(nn.Module):
    """Match M-CLIP's state keys, without downloading its backbone at init."""

    def __init__(self):
        super().__init__()
        cfg = AutoConfig.from_pretrained(ROOT / "models/xlm-roberta-large", local_files_only=True)
        self.transformer = AutoModel.from_config(cfg)
        clip = json.loads((ROOT / "models/mclip/config.json").read_text())
        self.LinearTransformation = nn.Linear(clip["transformerDimensions"], clip["numDims"])


class LocalSignSparK(Wilor_UNET):
    def load_and_freeze_clip(self, clip_version):
        encoder = LocalMultilingualCLIP()
        tokenizer = AutoTokenizer.from_pretrained(ROOT / "models/mclip", local_files_only=True)
        return self.freeze_params(encoder), tokenizer


def load_stream(stream, device="cpu"):
    if stream not in CHANNELS:
        raise ValueError(f"Unknown stream: {stream}")
    # Construct on meta to avoid an extra 5.6 GB random parameter allocation.
    with torch.device("meta"):
        model = LocalSignSparK(
            njoints=CHANNELS[stream], nfeats=1, latent_dim=512,
            dataset=stream, attention=False, keyframe_conditioned=True,
            length_mask_conditioned=True, unet_out_mult=8,
            text_conditioned=True, text_enc_dim=640,
        )
    path = ROOT / "models/signspark" / stream / "ema_0.9999_200000.pt"
    state = torch.load(path, weights_only=True, mmap=True, map_location="cpu")
    model.load_state_dict(state, strict=True, assign=True)
    # Hugging Face omits these deterministic, non-persistent buffers from weights.
    # Recreate them after meta construction; do not materialize unknown buffers.
    for name, buffer in list(model.named_buffers()):
        if not buffer.is_meta:
            continue
        module_name, _, buffer_name = name.rpartition(".")
        module = model.get_submodule(module_name)
        if buffer_name == "position_ids":
            value = torch.arange(buffer.shape[-1], dtype=buffer.dtype).expand(buffer.shape)
        elif buffer_name == "token_type_ids":
            value = torch.zeros(buffer.shape, dtype=buffer.dtype)
        elif buffer_name == "freqs_cis":
            value = precompute_freqs_cis(module.head_dim, buffer.shape[0], device="cpu")
        else:
            raise RuntimeError(f"Uninitialised buffer: {name}")
        setattr(module, buffer_name, value)
    return model.eval().requires_grad_(False).to(device)


def conditioning(text, batch, channels, frames, device):
    return {
        "y": {
            "text": [text] * batch,
            "mask": torch.ones(batch, 1, frames, dtype=torch.bool, device=device),
            "lengths": torch.full((batch,), frames, dtype=torch.long, device=device),
        },
        "obs_x0": torch.zeros(batch, channels, frames, device=device),
        "obs_mask": torch.zeros(batch, channels, frames, dtype=torch.bool, device=device),
    }
