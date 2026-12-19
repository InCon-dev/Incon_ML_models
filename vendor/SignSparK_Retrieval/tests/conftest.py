"""Synthetic LMDB + isolated-sign annotations shaped like the released data."""
import pickle

import numpy as np
import pytest

from signspark_retrieval.lmdb_io import write_lmdb

DIMS = {"left_features": 96, "right_features": 96, "body_features": 126, "face_features": 56}


def make_record(length, value, gloss="", text="", language="German"):
    rec = {"language": language, "translation": text, "gloss": gloss,
           "segment": np.ones(length, dtype=np.int64)}
    for k, d in DIMS.items():
        rec[k] = np.full((length, d), value, dtype=np.float32) + np.arange(length, dtype=np.float32)[:, None]
    return rec


@pytest.fixture
def data_root(tmp_path):
    """train: 3 videos with 'regen' at different offsets; test: 2 videos."""
    root = tmp_path / "data"
    train = {
        "v1": make_record(30, 0.0, "REGEN SONNE", "es regnet"),
        "v2": make_record(30, 1.0, "REGEN", "regen"),
        "v3": make_record(30, 100.0, "REGEN", "regen"),
    }
    test = {
        "t1": make_record(40, 10.0, "REGEN SONNE REGEN", "regen sonne regen"),
        "t2": make_record(20, 20.0, "SONNE", "sonne"),
    }
    write_lmdb(root / "lmdb" / "train" / "PHOENIX-2014T_reopt_train.lmdb", train.items())
    write_lmdb(root / "lmdb" / "test" / "PHOENIX-2014T_reopt_test.lmdb", test.items())

    ann = tmp_path / "annotations"
    ann.mkdir()
    rows = {
        "train": [("train/v1", "regen", 0, 10), ("train/v1", "sonne", 12, 20),
                  ("train/v2", "regen", 0, 10), ("train/v3", "regen", 0, 10)],
        "test": [("test/t1", "regen", 0, 8), ("test/t1", "sonne", 10, 20), ("test/t1", "regen", 22, 30),
                 ("test/t2", "sonne", 2, 12)],
    }
    # PHOENIX names carry no signer id; train mode reads them from this table
    (ann / "phoenix_iso_signers.tsv").write_text("v1\tS1\nv2\tS1\nv3\tS2\nt1\tS2\nt2\tS1\n")
    for split, items in rows.items():
        payload = [{"video_file": v, "label": g, "start": s, "end": e, "seq_len": e - s} for v, g, s, e in items]
        with open(ann / f"phoenix_iso.{split}", "wb") as f:
            pickle.dump(payload, f)
    return root, ann
