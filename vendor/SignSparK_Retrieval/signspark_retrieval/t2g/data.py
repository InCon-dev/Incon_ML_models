"""(text, gloss) pairs read from the SignSparK LMDBs."""
from __future__ import annotations

from pathlib import Path
from typing import List, Tuple

from torch.utils.data import Dataset

from ..datasets import DatasetSpec
from ..lmdb_io import LmdbReader, find_lmdb
from .model import build_prompt


def load_pairs(spec: DatasetSpec, data_root: str | Path, split: str) -> List[Tuple[str, str, str]]:
    """Return [(clip_id, translation, gloss)] for clips that have a gloss annotation."""
    pairs = []
    with LmdbReader(find_lmdb(data_root, spec.name, split)) as reader:
        for cid in reader.clip_ids:
            rec = reader.get_text(cid)
            if rec is None:
                continue
            gloss = " ".join(spec.normalize_glosses(rec["gloss"]))
            if gloss:
                pairs.append((cid, rec["translation"], gloss))
    return pairs


class T2GDataset(Dataset):
    def __init__(self, spec: DatasetSpec, data_root: str | Path, split: str, tokenizer):
        self.spec = spec
        self.tokenizer = tokenizer
        self.pairs = load_pairs(spec, data_root, split)

    def __len__(self) -> int:
        return len(self.pairs)

    def __getitem__(self, idx):
        return self.pairs[idx]

    def collate(self, batch):
        ids, texts, glosses = map(list, zip(*batch))
        prompts = [build_prompt(t, self.spec.language) for t in texts]
        enc = self.tokenizer(prompts, text_target=glosses, return_tensors="pt", padding=True, truncation=True)
        return ids, enc
