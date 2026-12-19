import numpy as np
import pytest

from signspark_retrieval.lmdb_io import STREAMS
from signspark_retrieval.stitch import SIGN, SIGN_START, TRANSITION, blend, stitch


def clip(length, value):
    return {k: np.full((length, 4), value, dtype=np.float32) for k in STREAMS}


def test_blend_is_strictly_between_endpoints():
    out = blend(np.zeros(3), np.ones(3), 7)
    assert out.shape == (7, 3)
    assert np.all(out > 0) and np.all(out < 1)
    assert np.all(np.diff(out[:, 0]) > 0)
    np.testing.assert_allclose(out[3], 0.5)  # symmetric easing


def test_stitch_lengths_and_segments():
    feats, seg = stitch([clip(5, 0.0), clip(3, 1.0)], transition_frames=7)
    assert len(seg) == 5 + 7 + 3
    assert all(len(feats[k]) == len(seg) for k in STREAMS)
    assert seg[0] == SIGN_START and seg[5 + 7] == SIGN_START
    assert np.all(seg[5:12] == TRANSITION)
    assert np.all(seg[1:5] == SIGN)


def test_single_clip_has_no_transition():
    _, seg = stitch([clip(4, 0.0)])
    assert seg.tolist() == [SIGN_START, SIGN, SIGN, SIGN]


def test_stitch_rejects_empty_and_ragged():
    with pytest.raises(ValueError):
        stitch([])
    bad = clip(4, 0.0)
    bad["face_features"] = bad["face_features"][:3]
    with pytest.raises(ValueError):
        stitch([bad])
