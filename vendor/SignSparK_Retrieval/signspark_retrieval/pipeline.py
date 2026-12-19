"""Text -> glosses -> retrieved clips -> stitched sequence, written as a SignSparK LMDB."""
from __future__ import annotations

import csv
import json
import logging
import shutil
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .datasets import DatasetSpec
from .dictionary import GlossDictionary
from .lmdb_io import LmdbReader, find_lmdb, write_lmdb
from .stitch import stitch

logger = logging.getLogger(__name__)

@dataclass
class Sentence:
    id: str
    text: str
    glosses: List[str] = field(default_factory=list)  # to retrieve (predicted or GT)
    gt_glosses: Optional[List[str]] = None
    gt_len: Optional[int] = None
    video: Optional[str] = None  # source video (test split only)


def sentences_from_split(spec: DatasetSpec, data_root, split: str) -> List[Sentence]:
    out = []
    with LmdbReader(find_lmdb(data_root, spec.name, split)) as reader:
        for cid in reader.clip_ids:
            rec = reader.get(cid)
            out.append(Sentence(id=cid, text=rec["translation"], gt_glosses=spec.normalize_glosses(rec["gloss"]),
                                gt_len=len(rec["segment"]), video=cid))
    return out


def sentences_from_file(path: str | Path) -> List[Sentence]:
    """One sentence per line, or `id<TAB>sentence`."""
    out = []
    for i, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines()):
        if not line.strip():
            continue
        sid, text = line.split("\t", 1) if "\t" in line else (f"sent_{i:05d}", line)
        out.append(Sentence(id=sid.strip(), text=text.strip()))
    return out


def read_gloss_file(path: str | Path, spec: DatasetSpec) -> Dict[str, List[str]]:
    """Gloss sequences keyed by id, from `id<TAB>glosses` or `id:glosses` lines (a `split/` prefix is dropped)."""
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        sid, gloss = line.split("\t", 1) if "\t" in line else line.split(":", 1)
        out[sid.strip().split("/")[-1]] = spec.normalize_glosses(gloss)
    return out


def resolve_oov(sentences: Sequence[Sentence], dictionary: GlossDictionary, spec: DatasetSpec,
                embed: bool = True, device: Optional[str] = None) -> Dict[str, str]:
    """Map every gloss missing from the dictionary onto a dictionary gloss (or drop it)."""
    from .oov import DEFAULT_EMBED_MODEL, resolve

    missing = {g for s in sentences for g in s.glosses if g not in dictionary}
    logger.info("%d distinct glosses missing from the %s dictionary", len(missing), dictionary.mode)
    if not missing:
        return {}
    return resolve(missing, dictionary.vocab, spec, DEFAULT_EMBED_MODEL if embed else None, device=device)[0]


def stitch_sentences(sentences: Sequence[Sentence], dictionary: GlossDictionary, spec: DatasetSpec, out_dir: str | Path,
        split: str = "test", oov_map: Optional[Dict[str, str]] = None) -> Path:
    """Stitch every sentence into <out_dir>/lmdb/<split>/<dataset>_stitch-<mode>_<split>.lmdb.

    Retrieved signs keep their frames (segment 1/2); the blended frames between them
    (segment 0) are placeholders for SignSparK to generate.
    """
    oov_map = oov_map or {}
    out_dir = Path(out_dir)
    lmdb_path = out_dir / "lmdb" / split / f"{spec.name}_stitch-{dictionary.mode}_{split}.lmdb"
    if lmdb_path.exists():
        shutil.rmtree(lmdb_path)
    best_case = dictionary.mode == "best_case"
    rows, records = [], []

    for s in sentences:
        used, clips, dropped, mapped, own, same_signer = [], [], [], [], 0, 0
        seen: Counter = Counter()
        signer = dictionary.signer_of(s.video) if s.video else None
        for g in s.glosses:
            target = g if g in dictionary else oov_map.get(g)
            if target is None:
                dropped.append(g)
                continue
            if target != g:
                mapped.append(f"{g}->{target}")
            inst = dictionary.lookup(target, video=s.video if best_case else None, occurrence=seen[target],
                                     signer=None if best_case else signer)
            seen[target] += 1
            own += int(inst.video == s.video)
            same_signer += int(signer is not None and dictionary.signer_of(inst.video) == signer)
            used.append(target)
            clips.append(inst.clip)
        row = {
            "id": s.id, "status": "ok" if clips else "empty",
            "n_gloss": len(s.glosses), "n_used": len(used), "n_mapped": len(mapped), "n_dropped": len(dropped),
            "n_own_video": own, "n_same_signer": same_signer, "gt_len": s.gt_len, "stitched_len": None,
            "glosses": " ".join(s.glosses), "used_glosses": " ".join(used),
            "mapped": " ".join(mapped), "dropped": " ".join(dropped), "text": s.text,
        }
        if clips:
            feats, segment = stitch(clips)
            row["stitched_len"] = len(segment)
            records.append((s.id, {"language": spec.language, "translation": s.text,
                                   "gloss": " ".join(used), "segment": segment, **feats}))
        rows.append(row)

    n = write_lmdb(lmdb_path, records)
    _write_report(out_dir, rows, dictionary)
    logger.info("Wrote %d/%d stitched sequences -> %s", n, len(rows), lmdb_path)
    return lmdb_path


def _write_report(out_dir: Path, rows: List[dict], dictionary: GlossDictionary) -> None:
    with open(out_dir / "metadata.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    total = sum(r["n_gloss"] for r in rows)
    summary = {
        "dataset": dictionary.dataset,
        "mode": dictionary.mode,
        "dictionary_split": dictionary.split,
        "dictionary_glosses": len(dictionary),
        "sentences": len(rows),
        "stitched": sum(r["status"] == "ok" for r in rows),
        "glosses": total,
        "glosses_mapped_pct": 100.0 * sum(r["n_mapped"] for r in rows) / max(total, 1),
        "glosses_dropped_pct": 100.0 * sum(r["n_dropped"] for r in rows) / max(total, 1),
        "clips_from_own_video_pct": 100.0 * sum(r["n_own_video"] for r in rows) / max(sum(r["n_used"] for r in rows), 1),
        "clips_from_same_signer_pct": 100.0 * sum(r["n_same_signer"] for r in rows) / max(sum(r["n_used"] for r in rows), 1),
        "stitched_len_max": max((r["stitched_len"] or 0) for r in rows),
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
