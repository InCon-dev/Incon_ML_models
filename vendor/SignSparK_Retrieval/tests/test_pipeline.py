import pytest
import json

import numpy as np

from signspark_retrieval import pipeline
from signspark_retrieval.cli import main
from signspark_retrieval.datasets import get_dataset
from signspark_retrieval.dictionary import build_dictionary
from signspark_retrieval.lmdb_io import LmdbReader
from signspark_retrieval.oov import normalize, resolve
from signspark_retrieval.t2g.metrics import wer

PHX = get_dataset("PHOENIX-2014T")


def test_oov_exact_and_fuzzy_without_embedding():
    vocab = ["schnee", "gewitter", "suedost"]
    mapping, stage = resolve(["SCHNEE", "süd-ost", "gewiter", "xyz"], vocab, PHX, embed_model=None)
    assert mapping == {"SCHNEE": "schnee", "süd-ost": "suedost", "gewiter": "gewitter"}
    assert stage["süd-ost"] == "exact" and stage["gewiter"] == "fuzzy"
    assert normalize("Süd-Ost", umlaut=True) == "suedost"


def test_read_gloss_file_formats(tmp_path):
    p = tmp_path / "g.txt"
    p.write_text("test/t1:REGEN sonne\nt2\tSONNE\n", encoding="utf-8")
    assert pipeline.read_gloss_file(p, PHX) == {"t1": ["regen", "sonne"], "t2": ["sonne"]}


def test_stitch_sentences_writes_signspark_lmdb(data_root, tmp_path):
    root, ann = data_root
    d = build_dictionary(PHX, "best_case", root, ann, eval_split="test")
    sents = pipeline.sentences_from_split(PHX, root, "test")
    for s in sents:
        s.glosses = list(s.gt_glosses) + ["unbekannt"]
    out = tmp_path / "out"
    path = pipeline.stitch_sentences(sents, d, PHX, out, oov_map={})
    assert path.name == "PHOENIX-2014T_stitch-best_case_test.lmdb"
    with LmdbReader(path) as r:
        rec = r.get("t1")
    assert rec["translation"] == "regen sonne regen"  # source sentence, not the glosses
    assert rec["gloss"] == "regen sonne regen"
    assert len(rec["segment"]) == 8 + 7 + 10 + 7 + 8
    assert np.count_nonzero(rec["segment"] == 2) == 3
    summary = json.loads((out / "summary.json").read_text())
    assert summary["stitched"] == 2 and summary["clips_from_own_video_pct"] == 100.0
    assert summary["glosses_dropped_pct"] > 0


def test_cli_stitch_gt_train_mode(data_root, tmp_path, monkeypatch):
    root, ann = data_root
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "cli_out"
    main(["stitch", "--dataset", "PHOENIX-2014T", "--mode", "train", "--glosses", "gt", "--no-embed",
          "--data-root", str(root), "--annotations", str(ann), "--out", str(out)])
    assert (tmp_path / "dictionaries" / "PHOENIX-2014T_train.pkl").exists()
    assert (out / "lmdb" / "test" / "PHOENIX-2014T_stitch-train_test.lmdb").exists()
    assert (out / "glosses.tsv").read_text().splitlines()[0] == "t1\tregen sonne regen"
    # t1 (S2): 'regen' x2 from S2's v3; 'sonne' has no S2 instance -> medoid (v1, S1). t2 (S1): 'sonne' from v1.
    assert json.loads((out / "summary.json").read_text())["clips_from_same_signer_pct"] == 75.0


def test_wer():
    assert wer(["a b c"], ["a c"]) == 100.0 / 3
    assert wer(["a b"], ["a b"]) == 0.0
