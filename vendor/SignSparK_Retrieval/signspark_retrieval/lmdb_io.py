"""Read and write LMDBs in the SignSparK record schema (see SignSparK DATA.md)."""
from __future__ import annotations

import io
import pickle
import sys
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Tuple

import lmdb
import numpy as np

# The released LMDBs were written with numpy 2.x; alias the module names for 1.x.
if int(np.__version__.split(".")[0]) < 2:  # pragma: no cover - environment dependent
    import numpy.core  # noqa: F401

    for _new, _old in (
        ("numpy._core", "numpy.core"),
        ("numpy._core.multiarray", "numpy.core.multiarray"),
        ("numpy._core.numeric", "numpy.core.numeric"),
    ):
        sys.modules.setdefault(_new, sys.modules[_old])

META_KEY = b"__meta__"
STREAMS = ("left_features", "right_features", "body_features", "face_features")
TEXT_FIELDS = ("language", "translation", "gloss")

Record = Dict[str, object]


def find_lmdb(data_root: str | Path, dataset: str, split: str) -> Path:
    """Locate ${DATA_ROOT}/lmdb/<split>/<dataset>_*<split>.lmdb."""
    split_dir = Path(data_root) / "lmdb" / split
    matches = sorted(split_dir.glob(f"{dataset}_*{split}.lmdb"))
    if not matches:
        raise FileNotFoundError(
            f"No LMDB for {dataset}/{split} under {split_dir}. "
            "Download it with SignSparK's tools/download_data.py and set DATA_ROOT."
        )
    if len(matches) > 1:
        raise RuntimeError(f"Several LMDBs match {dataset}/{split}: {matches}")
    return matches[0]


def _decode(raw: bytes) -> Record:
    with io.BytesIO(raw) as buf:
        npz = np.load(buf, allow_pickle=True)
        rec: Record = {k: str(npz[k][0]) for k in TEXT_FIELDS}
        rec["segment"] = np.asarray(npz["segment"])
        for k in STREAMS:
            rec[k] = np.asarray(npz[k], dtype=np.float32)
    return rec


def _encode(rec: Record) -> bytes:
    arrays = {k: np.array([str(rec[k])]) for k in TEXT_FIELDS}
    arrays["segment"] = np.asarray(rec["segment"], dtype=np.int64)
    for k in STREAMS:
        arrays[k] = np.asarray(rec[k], dtype=np.float32)
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    return buf.getvalue()


class LmdbReader:
    """Random access to one SignSparK LMDB."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.env = lmdb.open(str(path), readonly=True, lock=False, readahead=False, meminit=False)
        with self.env.begin(write=False) as txn:
            meta = pickle.loads(txn.get(META_KEY))
        self.clip_ids: List[str] = list(meta.get("clip_ids", []))

    def __len__(self) -> int:
        return len(self.clip_ids)

    def __contains__(self, clip_id: str) -> bool:
        with self.env.begin(write=False) as txn:
            return txn.get(clip_id.encode("utf-8")) is not None

    def get(self, clip_id: str) -> Optional[Record]:
        with self.env.begin(write=False) as txn:
            raw = txn.get(clip_id.encode("utf-8"))
        return None if raw is None else _decode(raw)

    def get_text(self, clip_id: str) -> Optional[Dict[str, str]]:
        """Only the text fields; skips decoding the pose arrays."""
        with self.env.begin(write=False) as txn:
            raw = txn.get(clip_id.encode("utf-8"))
        if raw is None:
            return None
        with io.BytesIO(raw) as buf:
            npz = np.load(buf, allow_pickle=True)
            return {k: str(npz[k][0]) for k in TEXT_FIELDS}

    def items(self, clip_ids: Optional[Iterable[str]] = None) -> Iterator[Tuple[str, Record]]:
        for cid in (self.clip_ids if clip_ids is None else clip_ids):
            rec = self.get(cid)
            if rec is not None:
                yield cid, rec

    def close(self) -> None:
        self.env.close()

    def __enter__(self) -> "LmdbReader":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def write_lmdb(path: str | Path, records: Iterable[Tuple[str, Record]], map_size: int = 1 << 40) -> int:
    """Write (clip_id, record) pairs plus the __meta__ index. Returns the clip count."""
    path = Path(path)
    if path.exists() and any(path.iterdir()):
        raise FileExistsError(f"{path} already exists; remove it or pass overwrite")
    path.mkdir(parents=True, exist_ok=True)
    env = lmdb.open(str(path), map_size=map_size)
    clip_ids: List[str] = []
    with env.begin(write=True) as txn:
        for cid, rec in records:
            txn.put(cid.encode("utf-8"), _encode(rec))
            clip_ids.append(cid)
        txn.put(META_KEY, pickle.dumps({"clip_ids": clip_ids, "num_clips": len(clip_ids)}))
    env.close()
    return len(clip_ids)
