"""Concatenate isolated-sign clips into one sequence with eased transitions."""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

import numpy as np

from .lmdb_io import STREAMS

Clip = Dict[str, np.ndarray]

# Segment labels, as in the SignSparK LMDBs.
TRANSITION, SIGN, SIGN_START = 0, 1, 2


def blend(prev: np.ndarray, nxt: np.ndarray, num_frames: int) -> np.ndarray:
    """Cosine-eased frames strictly between `prev` (D,) and `nxt` (D,). Returns (num_frames, D)."""
    alphas = np.linspace(0.0, 1.0, num_frames + 1, endpoint=False)[1:]
    eased = (1.0 - np.cos(alphas * np.pi)) / 2.0
    return np.stack([(1.0 - a) * prev + a * nxt for a in eased]).astype(np.float32)


def sign_segment(length: int) -> np.ndarray:
    seg = np.full(length, SIGN, dtype=np.int64)
    seg[0] = SIGN_START
    return seg


def stitch(clips: Sequence[Clip], transition_frames: int = 7) -> Tuple[Clip, np.ndarray]:
    """Join clips in order. Returns per-stream features and the per-frame segment labels."""
    if not clips:
        raise ValueError("stitch() needs at least one clip")
    parts: Dict[str, List[np.ndarray]] = {k: [] for k in STREAMS}
    segment: List[np.ndarray] = []
    for i, clip in enumerate(clips):
        lengths = {len(clip[k]) for k in STREAMS}
        if len(lengths) != 1:
            raise ValueError(f"clip {i} has streams of different lengths: {lengths}")
        if i > 0 and transition_frames > 0:
            for k in STREAMS:
                parts[k].append(blend(parts[k][-1][-1], clip[k][0], transition_frames))
            segment.append(np.full(transition_frames, TRANSITION, dtype=np.int64))
        for k in STREAMS:
            parts[k].append(np.asarray(clip[k], dtype=np.float32))
        segment.append(sign_segment(lengths.pop()))
    feats = {k: np.concatenate(v, axis=0) for k, v in parts.items()}
    return feats, np.concatenate(segment)
