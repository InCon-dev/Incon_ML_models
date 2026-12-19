import numpy as np
import pytest

from signspark_retrieval.datasets import get_dataset
from signspark_retrieval.dictionary import GlossDictionary, build_dictionary
from signspark_retrieval.lmdb_io import LmdbReader, write_lmdb

from .conftest import make_record

PHX = get_dataset("PHOENIX-2014T")


def test_lmdb_roundtrip_and_no_overwrite(tmp_path):
    rec = make_record(6, 2.0, "A B", "a b")
    write_lmdb(tmp_path / "x.lmdb", [("c1", rec)])
    with LmdbReader(tmp_path / "x.lmdb") as r:
        assert r.clip_ids == ["c1"]
        got = r.get("c1")
        assert got["gloss"] == "A B" and got["translation"] == "a b"
        np.testing.assert_array_equal(got["face_features"], rec["face_features"])
        assert r.get_text("c1")["language"] == "German"
    with pytest.raises(FileExistsError):
        write_lmdb(tmp_path / "x.lmdb", [("c1", rec)])


def test_best_case_uses_own_video_and_occurrence(data_root):
    root, ann = data_root
    d = build_dictionary(PHX, "best_case", root, ann, eval_split="test")
    assert d.split == "test" and set(d.vocab) == {"regen", "sonne"}
    first = d.lookup("regen", video="t1", occurrence=0)
    second = d.lookup("regen", video="t1", occurrence=1)
    assert (first.video, first.start, first.end) == ("t1", 0, 8)
    assert (second.video, second.start) == ("t1", 22)
    assert len(first.clip["left_features"]) == 8  # end is exclusive
    # 'regen' never occurs in t2, so it falls back to another test video
    assert d.lookup("regen", video="t2").video == "t1"
    assert d.lookup("sonne", video="t2").video == "t2"


def test_train_mode_keeps_one_medoid(data_root, tmp_path):
    root, ann = data_root
    d = build_dictionary(PHX, "train", root, ann)
    assert d.split == "train"
    assert all(len(v) == 1 for v in d.entries.values())
    # v1 (0.0) and v2 (1.0) are close, v3 (100.0) is the outlier; the medoid is not v3
    assert d.lookup("regen").video in {"v1", "v2"}
    assert d.lookup("regen", video="t1").video in {"v1", "v2"}  # video is ignored: no test data

    d.save(tmp_path / "d.pkl")
    again = GlossDictionary.load(tmp_path / "d.pkl")
    assert again.vocab == d.vocab and again.mode == "train"


def test_unknown_mode(data_root):
    root, ann = data_root
    with pytest.raises(ValueError):
        build_dictionary(PHX, "oracle", root, ann)


def test_train_mode_per_signer_instances(tmp_path):
    """Signer lookup returns that signer's instance; unknown signers fall back to the medoid."""
    import dataclasses
    import pickle

    spec = dataclasses.replace(PHX, signer_pattern=r"_(P\d+)_")
    root = tmp_path / "data"
    train = {"a_P1_x": make_record(12, 0.0), "b_P1_x": make_record(12, 1.0), "c_P1_x": make_record(12, 2.0),
             "d_P2_x": make_record(12, 100.0), "e_P2_x": make_record(12, 101.0)}
    write_lmdb(root / "lmdb" / "train" / "PHOENIX-2014T_reopt_train.lmdb", train.items())
    ann = tmp_path / "annotations"
    ann.mkdir()
    with open(ann / "phoenix_iso.train", "wb") as f:
        pickle.dump([{"video_file": f"train/{v}", "label": "regen", "start": 0, "end": 10, "seq_len": 10}
                     for v in train], f)

    d = build_dictionary(spec, "train", root, ann)
    assert set(d.by_signer["regen"]) == {"P1", "P2"}
    assert d.signer_of("S000020_P2_T00") == "P2"
    assert d.lookup("regen").video == "c_P1_x"                 # medoid of 0, 1, 2, 100, 101
    assert d.lookup("regen", signer="P1") is d.lookup("regen")  # P1's most typical is the medoid itself
    assert d.lookup("regen", signer="P2").video == "d_P2_x"    # P2's instance closest to the candidates
    assert d.lookup("regen", signer="P9").video == "c_P1_x"     # no instance by P9


def test_signer_table_for_datasets_without_ids_in_names(data_root):
    """PHOENIX names carry no signer: train needs annotations/phoenix_iso_signers.tsv, best_case does not."""
    root, ann = data_root
    d = build_dictionary(PHX, "train", root, ann)
    assert d.signer_of("v3") == "S2" and set(d.by_signer["regen"]) == {"S1", "S2"}
    assert d.lookup("regen", signer="S2").video == "v3"
    (ann / "phoenix_iso_signers.tsv").unlink()
    with pytest.raises(FileNotFoundError, match="signer"):
        build_dictionary(PHX, "train", root, ann)
    assert build_dictionary(PHX, "best_case", root, ann).lookup("sonne", video="t2").video == "t2"
