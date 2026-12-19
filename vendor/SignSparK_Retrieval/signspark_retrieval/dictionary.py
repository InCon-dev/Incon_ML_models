"""Isolated-sign dictionary: gloss -> pose clips cut from the SignSparK LMDBs.

``train``: train split; per gloss the medoid plus each signer's most typical clip.
``best_case``: eval split, the sentence's own clip first (upper bound).
"""
from __future__ import annotations

import logging
import pickle
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np
from tqdm import tqdm

from .datasets import DatasetSpec
from .lmdb_io import STREAMS, LmdbReader, find_lmdb
from .stitch import Clip

logger = logging.getLogger(__name__)

MODES = ("best_case", "train")
DESCRIPTOR_FRAMES = 16
MAX_MEDOID_CANDIDATES = 32
DICT_VERSION = 2  # bump when the pickled layout changes


@dataclass
class Instance:
    video: str
    start: int
    end: int  # exclusive
    clip: Clip


@dataclass
class GlossDictionary:
    dataset: str
    split: str
    mode: str
    entries: Dict[str, List[Instance]] = field(default_factory=dict)  # train: [medoid]
    by_signer: Dict[str, Dict[str, Instance]] = field(default_factory=dict)  # train: gloss -> signer -> clip
    signer_pattern: Optional[str] = None  # signer id from the video name (CSL-Daily) ...
    signers: Dict[str, str] = field(default_factory=dict)  # ... or from a video -> signer table (PHOENIX-2014T)
    version: int = DICT_VERSION

    def __contains__(self, gloss: str) -> bool:
        return gloss in self.entries

    def __len__(self) -> int:
        return len(self.entries)

    @property
    def vocab(self) -> List[str]:
        return sorted(self.entries)

    def signer_of(self, video: str) -> Optional[str]:
        if self.signer_pattern:
            m = re.search(self.signer_pattern, video)
            return m.group(1) if m else None
        return self.signers.get(video)

    def lookup(self, gloss: str, video: Optional[str] = None, occurrence: int = 0,
               signer: Optional[str] = None) -> Optional[Instance]:
        """Clip for `gloss`: the signer's (train), the video's own `occurrence`-th (best_case), else the default."""
        instances = self.entries.get(gloss)
        if not instances:
            return None
        if signer is not None and signer in self.by_signer.get(gloss, {}):
            return self.by_signer[gloss][signer]
        if video is not None:
            own = [inst for inst in instances if inst.video == video]
            if own:
                return own[occurrence % len(own)]
        return instances[0]

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f, protocol=pickle.HIGHEST_PROTOCOL)

    @staticmethod
    def load(path: str | Path) -> "GlossDictionary":
        with open(path, "rb") as f:
            return pickle.load(f)


def load_or_build(spec: DatasetSpec, mode: str, data_root: str | Path, annotations_dir: str | Path,
                  split: str = "test") -> GlossDictionary:
    """dictionaries/<dataset>_<mode>[_<split>].pkl, built on first use."""
    path = Path(f"dictionaries/{spec.name}_{mode}" + (f"_{split}" if mode == "best_case" else "") + ".pkl")
    if path.exists():
        d = GlossDictionary.load(path)
        if getattr(d, "version", 0) == DICT_VERSION:
            logger.info("Loaded %s (%d glosses)", path, len(d))
            return d
        logger.info("%s is from an older version; rebuilding", path)
    d = build_dictionary(spec, mode, data_root, annotations_dir, eval_split=split)
    d.save(path)
    logger.info("Saved dictionary -> %s", path)
    return d


def load_iso_annotations(annotations_dir: str | Path, spec: DatasetSpec, split: str) -> Dict[str, List[Tuple[str, int, int]]]:
    """Read annotations/<iso_prefix>.<split> into {video: [(gloss, start, end), ...]}."""
    path = Path(annotations_dir) / f"{spec.iso_prefix}.{split}"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found; fetch it with tools/download_models.py")
    with open(path, "rb") as f:
        rows = pickle.load(f)
    by_video: Dict[str, List[Tuple[str, int, int]]] = defaultdict(list)
    for row in rows:
        video = row["video_file"].split("/")[-1]
        by_video[video].append((row["label"], int(row["start"]), int(row["end"])))
    return by_video


def load_signer_table(spec: DatasetSpec, annotations_dir: str | Path) -> Dict[str, str]:
    """annotations/<iso_prefix>_signers.tsv (tools/make_signer_table.py) as {video: signer}."""
    path = Path(annotations_dir) / f"{spec.iso_prefix}_signers.tsv"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found: {spec.name} video names carry no signer id; "
                                "write it with tools/make_signer_table.py")
    with open(path, encoding="utf-8") as f:
        return dict(line.rstrip("\n").split("\t") for line in f if line.strip())


def _cut(rec: dict, start: int, end: int) -> Optional[Clip]:
    """Frames [start, end) of a sentence; the annotations' seq_len is end - start."""
    end = min(end, len(rec["segment"]))
    if end - start < 1:
        return None
    return {k: rec[k][start:end] for k in STREAMS}


def _descriptor(clip: Clip) -> np.ndarray:
    """Hands + upper body, resampled to a fixed length, flattened."""
    x = np.concatenate(
        [clip["left_features"][:, :90], clip["right_features"][:, :90], clip["body_features"][:, 66:]],
        axis=-1,
    )
    src = np.linspace(0.0, 1.0, len(x))
    dst = np.linspace(0.0, 1.0, DESCRIPTOR_FRAMES)
    out = np.stack([np.interp(dst, src, x[:, d]) for d in range(x.shape[1])], axis=1)
    return out.astype(np.float32).ravel()


def _medoid(descriptors: np.ndarray) -> int:
    sq = (descriptors ** 2).sum(1)
    dist = np.sqrt(np.maximum(sq[:, None] + sq[None, :] - 2.0 * descriptors @ descriptors.T, 0.0))
    return int(dist.sum(1).argmin())


def build_dictionary(
    spec: DatasetSpec,
    mode: str,
    data_root: str | Path,
    annotations_dir: str | Path,
    eval_split: str = "test",
    seed: int = 0,
) -> GlossDictionary:
    """Build the dictionary for `mode`. `eval_split` is the split best_case draws from."""
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, got {mode!r}")
    split = eval_split if mode == "best_case" else "train"
    annotations = load_iso_annotations(annotations_dir, spec, split)
    reader = LmdbReader(find_lmdb(data_root, spec.name, split))
    videos = [v for v in annotations if v in reader]
    if len(videos) < len(annotations):
        logger.warning("%d/%d annotated videos are not in the %s LMDB; skipped",
                       len(annotations) - len(videos), len(annotations), split)

    d = GlossDictionary(dataset=spec.name, split=split, mode=mode, signer_pattern=spec.signer_pattern)
    if not spec.signer_pattern:
        try:
            d.signers = load_signer_table(spec, annotations_dir)
        except FileNotFoundError:
            if mode == "train":  # train retrieves by signer; best_case only reports it
                raise
    if mode == "best_case":
        d.entries = _collect_all(reader, annotations, videos)
        for insts in d.entries.values():
            insts.sort(key=lambda i: (i.video, i.start))
    else:
        d.entries, d.by_signer = _collect_medoids(reader, annotations, videos, seed, d.signer_of)
    reader.close()
    logger.info("%s/%s dictionary: %d glosses", spec.name, mode, len(d))
    return d


def _collect_all(reader, annotations, videos) -> Dict[str, List[Instance]]:
    entries: Dict[str, List[Instance]] = defaultdict(list)
    for video in tqdm(videos, desc="Cutting clips"):
        rec = reader.get(video)
        for gloss, start, end in annotations[video]:
            clip = _cut(rec, start, end)
            if clip is not None:
                entries[gloss].append(Instance(video, start, end, clip))
    return entries


def _collect_medoids(reader, annotations, videos, seed, signer_of: Callable[[str], Optional[str]]):
    """Medoid per gloss (among sampled candidates) and each signer's clip closest to those candidates."""
    rng = np.random.default_rng(seed)
    by_gloss: Dict[str, List[Tuple[str, int, int]]] = defaultdict(list)
    for video in videos:
        for gloss, start, end in annotations[video]:
            by_gloss[gloss].append((video, start, end))
    # Cap the candidates per gloss so the pairwise distances stay cheap.
    candidates: Dict[str, List[Tuple[str, int, int]]] = {}
    for gloss, occ in by_gloss.items():
        if len(occ) > MAX_MEDOID_CANDIDATES:
            idx = rng.choice(len(occ), MAX_MEDOID_CANDIDATES, replace=False)
            occ = [occ[i] for i in sorted(idx)]
        candidates[gloss] = occ

    wanted: Dict[str, List[Tuple[str, int, int]]] = defaultdict(list)
    for gloss, occ in by_gloss.items():
        for video, start, end in occ:
            wanted[video].append((gloss, start, end))

    descriptors: Dict[str, Dict[Tuple[str, int, int], np.ndarray]] = defaultdict(dict)
    for video in tqdm(sorted(wanted), desc="Describing instances"):
        rec = reader.get(video)
        for gloss, start, end in wanted[video]:
            clip = _cut(rec, start, end)
            if clip is not None:
                descriptors[gloss][(video, start, end)] = _descriptor(clip)

    def instance(key):
        video, start, end = key
        return Instance(video, start, end, _cut(reader.get(video), start, end))

    entries: Dict[str, List[Instance]] = {}
    by_signer: Dict[str, Dict[str, Instance]] = {}
    for gloss, desc in tqdm(descriptors.items(), desc="Choosing medoids"):
        cand = [k for k in candidates[gloss] if k in desc]
        ref = np.stack([desc[k] for k in cand])
        best = cand[_medoid(ref)] if len(cand) > 1 else cand[0]
        entries[gloss] = [instance(best)]
        keys = list(desc)
        cost = _summed_distance(np.stack([desc[k] for k in keys]), ref)
        chosen: Dict[str, Tuple[float, Tuple[str, int, int]]] = {}
        for key, c in zip(keys, cost):
            signer = signer_of(key[0])
            if signer is not None and (signer not in chosen or c < chosen[signer][0]):
                chosen[signer] = (c, key)
        by_signer[gloss] = {sg: (entries[gloss][0] if key == best else instance(key)) for sg, (_, key) in chosen.items()}
    return entries, by_signer


def _summed_distance(x: np.ndarray, ref: np.ndarray) -> np.ndarray:
    """For each row of x, the summed Euclidean distance to the rows of ref."""
    d = (x ** 2).sum(1)[:, None] + (ref ** 2).sum(1)[None, :] - 2.0 * x @ ref.T
    return np.sqrt(np.maximum(d, 0.0)).sum(1)
