"""Per-dataset settings. Only datasets with gloss annotations are supported."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional


@dataclass(frozen=True)
class DatasetSpec:
    name: str              # LMDB prefix, e.g. PHOENIX-2014T_reopt_test.lmdb
    language: str          # value of the LMDB `language` field
    mbart_lang: str        # MBart language code used by the T2G tokenizer
    iso_prefix: str        # annotations/<iso_prefix>.<split>
    lowercase_gloss: bool  # T2G and the isolated-sign labels use lowercase glosses
    umlaut: bool           # OOV normalisation expands ä/ö/ü/ß
    fuzzy_cutoff: float    # difflib ratio for OOV fuzzy matching
    oov_threshold: float   # min cosine similarity for OOV embedding matching
    signer_pattern: Optional[str] = None  # signer id in video names; else annotations/<iso_prefix>_signers.tsv

    def normalize_glosses(self, text: str) -> List[str]:
        """Split a gloss string into tokens in dictionary form."""
        if self.lowercase_gloss:
            text = text.lower()
        return text.split()


DATASETS: Dict[str, DatasetSpec] = {
    "PHOENIX-2014T": DatasetSpec(
        name="PHOENIX-2014T",
        language="German",
        mbart_lang="de_DE",
        iso_prefix="phoenix_iso",
        lowercase_gloss=True,
        umlaut=True,
        fuzzy_cutoff=0.86,
        oov_threshold=0.755,
    ),
    "CSL-Daily": DatasetSpec(
        name="CSL-Daily",
        language="Chinese",
        mbart_lang="zh_CN",
        iso_prefix="csl_iso",
        lowercase_gloss=False,
        umlaut=False,  # fuzzy is ~a no-op on single-character glosses; the embedding stage does the work
        fuzzy_cutoff=0.90,
        oov_threshold=0.69,
        signer_pattern=r"_(P\d+)_",  # S000020_P0004_T00 -> P0004
    ),
}


def get_dataset(name: str) -> DatasetSpec:
    if name not in DATASETS:
        raise KeyError(f"Unknown dataset {name!r}; choose from {sorted(DATASETS)}")
    return DATASETS[name]
