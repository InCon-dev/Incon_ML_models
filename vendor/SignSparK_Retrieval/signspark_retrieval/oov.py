"""Map glosses missing from the dictionary onto dictionary glosses.

Three stages, cheapest first; a gloss stops at the first stage that resolves it:

1. exact match after orthographic normalisation (case, hyphens, umlauts)
2. difflib fuzzy match on the normalised strings
3. nearest neighbour in sentence-embedding space

The embedding stage runs last because on its own it confuses near-spellings with
different meanings (e.g. neue -> neun). Unresolved glosses are dropped.
"""
from __future__ import annotations

import difflib
import logging
from typing import Dict, Iterable, List, Optional, Tuple

from .datasets import DatasetSpec

logger = logging.getLogger(__name__)

DEFAULT_EMBED_MODEL = "Qwen/Qwen3-Embedding-4B"
_UMLAUTS = (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"))


def normalize(gloss: str, umlaut: bool = False) -> str:
    g = gloss.strip().lower()
    if umlaut:
        for a, b in _UMLAUTS:
            g = g.replace(a, b)
    for ch in "-_ :":
        g = g.replace(ch, "")
    return g


def resolve(missing: Iterable[str], vocab: Iterable[str], spec: DatasetSpec,
            embed_model: Optional[str] = DEFAULT_EMBED_MODEL, embed_threshold: Optional[float] = None,
            device: Optional[str] = None) -> Tuple[Dict[str, str], Dict[str, str]]:
    """Return ({missing: dictionary_gloss}, {missing: stage}). `embed_model=None` skips stage 3."""
    vocab = sorted(vocab)
    norm_map: Dict[str, str] = {}
    for g in vocab:
        norm_map.setdefault(normalize(g, spec.umlaut), g)  # first key wins on collision
    norm_keys = list(norm_map)

    mapping: Dict[str, str] = {}
    stage: Dict[str, str] = {}
    fuzzy_left: List[str] = []
    for g in sorted(set(missing)):
        ng = normalize(g, spec.umlaut)
        if ng in norm_map:
            mapping[g], stage[g] = norm_map[ng], "exact"
        else:
            fuzzy_left.append(g)

    embed_left: List[str] = []
    for g in fuzzy_left:
        m = difflib.get_close_matches(normalize(g, spec.umlaut), norm_keys, n=1, cutoff=spec.fuzzy_cutoff)
        if m:
            mapping[g], stage[g] = norm_map[m[0]], "fuzzy"
        else:
            embed_left.append(g)

    if embed_left and embed_model is not None:
        threshold = spec.oov_threshold if embed_threshold is None else embed_threshold
        for g, (target, sim) in _embed_nearest(embed_left, vocab, embed_model, device).items():
            if sim >= threshold:
                mapping[g], stage[g] = target, f"embed:{sim:.3f}"

    counts: Dict[str, int] = {}
    for s in stage.values():
        counts[s.split(":")[0]] = counts.get(s.split(":")[0], 0) + 1
    logger.info("OOV: %d missing -> resolved %s, dropped %d",
                len(fuzzy_left) + counts.get("exact", 0), counts, len(set(missing)) - len(mapping))
    return mapping, stage


def _embed_nearest(queries: List[str], vocab: List[str], model_name: str, device: Optional[str]) -> Dict[str, Tuple[str, float]]:
    import torch
    from sentence_transformers import SentenceTransformer

    model = SentenceTransformer(model_name, device=device)
    # Query format the thresholds were tuned with.
    q = model.encode([f"<{g}> = " for g in queries], convert_to_tensor=True, show_progress_bar=False)
    d = model.encode(vocab, convert_to_tensor=True, show_progress_bar=False)
    sims = model.similarity(q, d)
    out = {}
    for i, g in enumerate(queries):
        j = int(torch.argmax(sims[i]))
        out[g] = (vocab[j], float(sims[i][j]))
    del model
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return out
