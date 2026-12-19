"""Gloss-level scores: corpus BLEU and WER."""
from __future__ import annotations

from typing import Dict, List, Sequence


def edit_distance(ref: Sequence[str], hyp: Sequence[str]) -> int:
    prev = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        cur = [i] + [0] * len(hyp)
        for j, h in enumerate(hyp, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (r != h))
        prev = cur
    return prev[-1]


def wer(refs: List[str], hyps: List[str]) -> float:
    errors = sum(edit_distance(r.split(), h.split()) for r, h in zip(refs, hyps))
    words = sum(len(r.split()) for r in refs)
    return 100.0 * errors / max(words, 1)


def score(refs: List[str], hyps: List[str]) -> Dict[str, float]:
    from sacrebleu.metrics import BLEU

    return {
        "bleu1": BLEU(max_ngram_order=1).corpus_score(hyps, [refs]).score,
        "bleu4": BLEU().corpus_score(hyps, [refs]).score,
        "wer": wer(refs, hyps),
    }
