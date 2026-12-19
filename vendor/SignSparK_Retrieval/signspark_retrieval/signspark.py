"""Run SignSparK on a stitched run and merge its samples back into one LMDB.

Keyframes: ``dense`` keeps every retrieved sign frame (SignSparK fills only the
transitions); ``sparse`` keeps first/middle/last of each sign.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import numpy as np

from .lmdb_io import LmdbReader, write_lmdb

logger = logging.getLogger(__name__)

POLICIES = ("dense", "sparse")
SIGNSPARK_STREAMS = ("hand", "body", "face")
BODY_SKIP = 11 * 6  # leading body joints (legs/spine) SignSparK does not predict
_WRITTEN = re.compile(r"### Written the decoded output to (\S+\.npy)")


# ── Keyframes ────────────────────────────────────────────────────────────────
def sign_bounds(segment: np.ndarray) -> List[tuple]:
    """[(start, end_inclusive), ...] for each sign, as SignSparK's `_segment_bounds`."""
    padded = np.concatenate([[0], np.asarray(segment) > 0, [0]]).astype(np.int8)
    edges = np.diff(padded)
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1) - 1
    # A 2 inside a run marks a new sign that follows the previous one with no gap.
    bounds = []
    for s, e in zip(starts, ends):
        cuts = [s] + [i for i in range(s + 1, e + 1) if segment[i] == 2] + [e + 1]
        bounds.extend((a, b - 1) for a, b in zip(cuts[:-1], cuts[1:]))
    return bounds


def keyframes_for(segment: np.ndarray, policy: str) -> List[int]:
    if policy == "dense":
        return np.flatnonzero(np.asarray(segment) > 0).tolist()
    if policy == "sparse":
        # Plain ints: SignSparK torch.loads this with weights_only=True, which rejects numpy scalars.
        return sorted({int(f) for s, e in sign_bounds(segment) for f in (s, (s + e) // 2, e)})
    raise ValueError(f"policy must be one of {POLICIES}, got {policy!r}")


def write_keyframe_file(lmdb_path: str | Path, split: str, policy: str, out: str | Path) -> Path:
    """SignSparK `custom_keyframe_file`: torch.save({split: {clip_id: [frame, ...]}})."""
    import torch

    with LmdbReader(lmdb_path) as reader:
        table = {cid: keyframes_for(rec["segment"], policy) for cid, rec in reader.items()}
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    torch.save({split: table}, out)
    return out


# ── Left-hand convention (see SignSparK DATA.md) ─────────────────────────────
_FLIP = np.array([[1, -1, -1], [-1, 1, 1], [-1, 1, 1]], dtype=np.float32)


def flip_left_hand(left: np.ndarray) -> np.ndarray:
    """Conjugate rot6D by diag(1,-1,-1): SMPLX-left <-> right-hand convention (self-inverse)."""
    x = left[:, :90].reshape(-1, 15, 6).astype(np.float32)
    a1, a2 = x[..., :3], x[..., 3:]
    b1 = a1 / np.linalg.norm(a1, axis=-1, keepdims=True)
    b2 = a2 - (b1 * a2).sum(-1, keepdims=True) * b1
    b2 = b2 / np.linalg.norm(b2, axis=-1, keepdims=True)
    mats = np.stack([b1, b2, np.cross(b1, b2)], axis=-2) * _FLIP
    return mats[..., :2, :].reshape(len(left), 90)


# ── Running SignSparK ────────────────────────────────────────────────────────
# sample.py settings: one candidate, 50 ODE steps, SignSparK's 304-frame window.
SAMPLE_ARGS = ("eval.max_samples=-1", "eval.candidate_num=1", "eval.ode_stepnum=50", "eval.batch_size=64",
               "eval.seed=123", "seq_len=304", "eval.seq_len=304", "flip_left_hand=True")
CKPT = "ema_0.9999_200000.pt"


def find_stitched_lmdb(run_dir: str | Path) -> Path:
    matches = sorted((Path(run_dir) / "lmdb").glob("*/*_stitch-*.lmdb"))
    if len(matches) != 1:
        raise FileNotFoundError(f"expected one stitched LMDB under {run_dir}/lmdb, found {matches}")
    return matches[0]


def generate(run_dir: str | Path, signspark_dir: str | Path, ckpt_dir: str | Path, policy: str = "dense",
             python: str = sys.executable) -> Path:
    """Sample hand, body and face with SignSparK's sample.py, then merge. Returns the merged LMDB."""
    if policy not in POLICIES:
        raise ValueError(f"policy must be one of {POLICIES}, got {policy!r}")
    run_dir, signspark_dir = Path(run_dir).resolve(), Path(signspark_dir).resolve()
    stitched = find_stitched_lmdb(run_dir)
    split = stitched.parent.name
    name = stitched.name[: -len(f"_{split}.lmdb")]  # e.g. CSL-Daily_stitch-train
    work = run_dir / "signspark" / policy
    work.mkdir(parents=True, exist_ok=True)
    kf_file = write_keyframe_file(stitched, split, policy, work / "keyframes.pt")
    # sample.py names its dump after the note; make it unique so concurrent runs don't collide
    note = f"{name}-{policy}-{run_dir.name}-{os.getpid()}"

    for stream in SIGNSPARK_STREAMS:
        ckpt = Path(ckpt_dir) / stream / CKPT
        if not ckpt.exists():
            raise FileNotFoundError(f"{ckpt} not found; --ckpt-dir must hold {{hand,body,face}}/{CKPT}")
        cmd = [python, "sample.py", f"data_v2={stream}", "data_v2/common@common=inference",
               f"eval.model_path={ckpt}", f"base_path={run_dir / 'lmdb'}", f"{split}_data=[{name}]",
               f"eval.split={split}", *SAMPLE_ARGS, f"custom_keyframe_file={kf_file}", f"eval.note={note}",
               f"hydra.run.dir={work / 'hydra' / stream}"]
        log_path = work / f"{stream}.log"
        logger.info("SignSparK %s stream -> %s", stream, log_path)
        with open(log_path, "w") as log:
            code = subprocess.call(cmd, cwd=signspark_dir, env={**os.environ, "DATA_ROOT": str(run_dir)},
                                   stdout=log, stderr=subprocess.STDOUT)
        written = _WRITTEN.findall(log_path.read_text(errors="replace"))
        if code != 0 or not written:
            raise RuntimeError(f"SignSparK sampling failed for the {stream} stream (exit {code}); see {log_path}")
        dump = Path(written[-1])
        shutil.move(str(dump), work / f"{stream}.npy")
        try:  # sample.py makes a fresh folder next to the checkpoint for every run
            dump.parent.rmdir()
        except OSError:
            pass
    return merge(run_dir, policy)


# ── Reading the samples back ─────────────────────────────────────────────────
def _load_stream(path: Path) -> Dict[str, np.ndarray]:
    d = np.load(path, allow_pickle=True).item()
    return {
        "pred": d["pred_poses"][0],  # (B, C, T), first candidate
        "lengths": np.asarray(d["lengths"][0]),
        "names": [str(n) for n in d["video_names"][0]],
    }


def load_generated(work: str | Path) -> Dict[str, Dict[str, np.ndarray]]:
    """{clip_id: streams} from the sample.py dumps, trimmed, left hand back in SMPLX-left."""
    work = Path(work)
    out: Dict[str, Dict[str, np.ndarray]] = {}
    hand = _load_stream(work / "hand.npy")
    for i in range(0, len(hand["names"]), 2):
        cid, n = hand["names"][i], int(hand["lengths"][i])
        out.setdefault(cid, {})
        out[cid]["left_features"] = flip_left_hand(hand["pred"][i, :, :n].T)
        out[cid]["right_features"] = hand["pred"][i + 1, :, :n].T.astype(np.float32)
    for stream, key in (("body", "body60"), ("face", "face_features")):
        s = _load_stream(work / f"{stream}.npy")
        for i, cid in enumerate(s["names"]):
            out.setdefault(cid, {})[key] = s["pred"][i, :, : int(s["lengths"][i])].T.astype(np.float32)
    return out


def merge(run_dir: str | Path, policy: str) -> Path:
    """Merge the sampled streams into one SignSparK-schema LMDB, with the kept frames pasted back exactly."""
    run_dir = Path(run_dir)
    work = run_dir / "signspark" / policy
    stitched = find_stitched_lmdb(run_dir)
    split = stitched.parent.name
    dataset, mode = stitched.name[: -len(f"_{split}.lmdb")].split("_stitch-")
    out = work / "lmdb" / split / f"{dataset}_signspark-{mode}-{policy}_{split}.lmdb"
    if out.exists():
        shutil.rmtree(out)

    gen = load_generated(work)
    records = []
    with LmdbReader(stitched) as reader:
        for cid, rec in reader.items():
            g = gen.get(cid)
            if g is None or len(g) < 4:
                logger.warning("%s: missing from the SignSparK samples, skipped", cid)
                continue
            n = min(len(v) for v in g.values())
            seg = rec["segment"][:n]
            body = np.concatenate([rec["body_features"][:n, :BODY_SKIP], g["body60"][:n]], axis=-1)
            new = {"language": rec["language"], "translation": rec["translation"], "gloss": rec["gloss"],
                   "segment": seg, "left_features": g["left_features"][:n], "right_features": g["right_features"][:n],
                   "body_features": body, "face_features": g["face_features"][:n]}
            kf = np.asarray(keyframes_for(seg, policy), dtype=int)
            for k in ("left_features", "right_features", "body_features", "face_features"):
                new[k][kf] = rec[k][kf, : new[k].shape[1]]  # SignSparK lets kept frames drift
            records.append((cid, new))
    n = write_lmdb(out, records)
    logger.info("Merged %d SignSparK sequences -> %s", n, out)
    return out
