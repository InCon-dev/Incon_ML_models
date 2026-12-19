import numpy as np
import pytest

from signspark_retrieval.lmdb_io import LmdbReader, write_lmdb
from signspark_retrieval.signspark import flip_left_hand, keyframes_for, merge, sign_bounds, write_keyframe_file
from signspark_retrieval.stitch import stitch

from .conftest import make_record


def test_keyframe_policies():
    seg = np.array([2, 1, 1, 1, 1, 0, 0, 2, 1, 1])
    assert sign_bounds(seg) == [(0, 4), (7, 9)]
    assert keyframes_for(seg, "sparse") == [0, 2, 4, 7, 8, 9]
    assert keyframes_for(seg, "dense") == [0, 1, 2, 3, 4, 7, 8, 9]
    # back-to-back signs (no transition frames) are still split on the 2
    assert sign_bounds(np.array([2, 1, 2, 1, 1])) == [(0, 1), (2, 4)]
    with pytest.raises(ValueError):
        keyframes_for(seg, "every_other")


@pytest.mark.parametrize("policy", ["dense", "sparse"])
def test_keyframe_file_loads_weights_only(tmp_path, policy):
    """SignSparK reads the file with torch.load(weights_only=True): plain ints only."""
    import torch

    seg = np.array([2, 1, 1, 1, 1, 0, 0, 2, 1, 1], dtype=np.int8)
    write_lmdb(tmp_path / "x.lmdb", [("clip", {**make_record(len(seg), 1.0), "segment": seg})])
    out = write_keyframe_file(tmp_path / "x.lmdb", "test", policy, tmp_path / "kf.pt")
    table = torch.load(out, weights_only=True)
    assert table["test"]["clip"] == keyframes_for(seg, policy)


def _random_hand(n, rng):
    """Valid rot6D (first two rows of rotation matrices), 15 joints."""
    q, _ = np.linalg.qr(rng.normal(size=(n * 15, 3, 3)))
    return q[:, :2, :].reshape(n, 90).astype(np.float32)


def test_flip_left_hand_is_an_involution():
    x = _random_hand(6, np.random.default_rng(0))
    np.testing.assert_allclose(flip_left_hand(flip_left_hand(x)), x, atol=1e-5)
    assert not np.allclose(flip_left_hand(x), x)


def test_merge_rebuilds_full_records(tmp_path):
    """Fake sample.py dumps -> one LMDB in the dataset schema; transitions are SignSparK's."""
    rng = np.random.default_rng(0)
    run = tmp_path / "run"
    feats, seg = stitch([{k: v[:5] for k, v in make_record(5, 1.0).items() if k.endswith("features")},
                         {k: v[:4] for k, v in make_record(4, 2.0).items() if k.endswith("features")}])
    rec = {"language": "German", "translation": "satz", "gloss": "a b", "segment": seg, **feats}
    write_lmdb(run / "lmdb" / "test" / "PHOENIX-2014T_stitch-train_test.lmdb", [("t1", rec)])

    T, pad = len(seg), 20  # SignSparK pads to its window; `lengths` says what is real
    left, right = _random_hand(T, rng), _random_hand(T, rng)
    body, face = rng.normal(size=(T, 60)).astype(np.float32), rng.normal(size=(T, 56)).astype(np.float32)

    def dump(name, per_clip, names):
        arr = np.stack([np.pad(x.T, ((0, 0), (0, pad))) for x in per_clip])[None]
        np.save(work / f"{name}.npy", {"pred_poses": arr, "lengths": np.array([[T] * len(per_clip)]),
                                       "video_names": np.array([names])})

    work = run / "signspark" / "dense"
    work.mkdir(parents=True)
    dump("hand", [flip_left_hand(left), right], ["t1", "t1"])  # sample.py gives the left hand flipped
    dump("body", [body], ["t1"])
    dump("face", [face], ["t1"])

    out = merge(run, "dense")
    assert out.name == "PHOENIX-2014T_signspark-train-dense_test.lmdb"
    with LmdbReader(out) as r:
        got = r.get("t1")
    t = seg == 0  # transition frames come from SignSparK
    assert got["translation"] == "satz" and np.array_equal(got["segment"], seg)
    np.testing.assert_allclose(got["left_features"][t], left[t], atol=1e-5)  # flipped back to SMPLX-left
    np.testing.assert_allclose(got["right_features"][t], right[t])
    np.testing.assert_allclose(got["body_features"][:, :66], feats["body_features"][:, :66])
    np.testing.assert_allclose(got["body_features"][t, 66:], body[t])
    np.testing.assert_allclose(got["face_features"][t], face[t])


def test_merge_pastes_keyframes(tmp_path):
    """Sign frames are the stitched ones exactly, transitions are SignSparK's."""
    rng = np.random.default_rng(1)
    run = tmp_path / "run"
    feats, seg = stitch([{k: v[:3] for k, v in make_record(3, 1.0).items() if k.endswith("features")},
                         {k: v[:3] for k, v in make_record(3, 2.0).items() if k.endswith("features")}],
                        transition_frames=2)
    write_lmdb(run / "lmdb" / "test" / "PHOENIX-2014T_stitch-train_test.lmdb",
               [("t1", {"language": "German", "translation": "s", "gloss": "a b", "segment": seg, **feats})])
    T = len(seg)
    work = run / "signspark" / "dense"
    work.mkdir(parents=True)
    body = rng.normal(size=(T, 60)).astype(np.float32)
    for name, per_clip, names in (("hand", [_random_hand(T, rng), _random_hand(T, rng)], ["t1", "t1"]),
                                  ("body", [body], ["t1"]),
                                  ("face", [rng.normal(size=(T, 56)).astype(np.float32)], ["t1"])):
        np.save(work / f"{name}.npy", {"pred_poses": np.stack([x.T for x in per_clip])[None],
                                       "lengths": np.array([[T] * len(per_clip)]), "video_names": np.array([names])})
    with LmdbReader(merge(run, "dense")) as r:
        got = r.get("t1")
    sign, trans = seg > 0, seg == 0
    np.testing.assert_allclose(got["body_features"][sign], feats["body_features"][sign])
    np.testing.assert_allclose(got["body_features"][trans, 66:], body[trans])
    np.testing.assert_allclose(got["right_features"][sign], feats["right_features"][sign, :90])
