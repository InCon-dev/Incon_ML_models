"""Command line interface: `signspark-retrieval <command> --help`."""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

from .datasets import DATASETS, get_dataset
from .dictionary import MODES

logger = logging.getLogger("signspark_retrieval")


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--data-root", default=os.getenv("DATA_ROOT", "data"),
                   help="SignSparK data folder with lmdb/{train,dev,test} (default: $DATA_ROOT)")
    p.add_argument("--device", default=None, help="e.g. cuda:0; default cuda if available")


def _source(p: argparse.ArgumentParser) -> None:
    src = p.add_mutually_exclusive_group()
    src.add_argument("--split", default="test", choices=["train", "dev", "test"],
                     help="the sentences of this split (default)")
    src.add_argument("--text-file", default=None, help="your own sentences: one per line, or `id<TAB>sentence`")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="signspark-retrieval",
                                     description="Text -> glosses -> stitched SignSparK LMDB -> SignSparK.")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("text2gloss", help="translate sentences to glosses")
    p.add_argument("model_dir")
    p.add_argument("--out", required=True, help="output TSV: id<TAB>glosses")
    _source(p)
    _common(p)

    p = sub.add_parser("stitch", help="glosses -> retrieved signs -> stitched SignSparK LMDB")
    p.add_argument("--dataset", required=True, choices=sorted(DATASETS))
    p.add_argument("--mode", required=True, choices=MODES,
                   help="train: train-split signs, by the test signer where possible. "
                        "best_case: the test split's own signs (upper bound)")
    p.add_argument("--glosses", default="t2g", help="`t2g` (needs --t2g), `gt`, or a TSV from text2gloss")
    p.add_argument("--t2g", default=None, help="T2G model directory")
    p.add_argument("--no-embed", action="store_true",
                   help="map unknown glosses by exact/fuzzy match only (skips the ~8 GB embedding model)")
    p.add_argument("--annotations", default=os.getenv("SIGNSPARK_ANNOTATIONS", "checkpoints/annotations"),
                   help="isolated-sign annotations folder (default: $SIGNSPARK_ANNOTATIONS)")
    p.add_argument("--out", required=True, help="output directory; pass it to `generate`")
    _source(p)
    _common(p)

    p = sub.add_parser("generate", help="fill the stitched transitions with SignSparK")
    p.add_argument("run_dir", help="output directory of `stitch`")
    p.add_argument("--keyframes", default="dense", choices=["dense", "sparse"],
                   help="dense: keep every retrieved sign frame. sparse: keep first/middle/last of each sign")
    p.add_argument("--signspark", default=os.getenv("SIGNSPARK_DIR"), help="SignSparK repo (default: $SIGNSPARK_DIR)")
    p.add_argument("--ckpt-dir", default=os.getenv("SIGNSPARK_CKPT_DIR"),
                   help="SignSparK checkpoints, {hand,body,face}/ema_0.9999_200000.pt (default: $SIGNSPARK_CKPT_DIR)")
    p.add_argument("--python", default=os.getenv("SIGNSPARK_PYTHON", sys.executable),
                   help="python of the SignSparK environment (default: $SIGNSPARK_PYTHON)")

    p = sub.add_parser("t2g-train", help="fine-tune the text-to-gloss model")
    p.add_argument("config", help="configs/t2g/<dataset>.yaml")
    p.add_argument("--out", required=True, help="run directory; the best model lands in <out>/best")
    _common(p)

    p = sub.add_parser("t2g-test", help="score a T2G model (BLEU / WER) on dev and test")
    p.add_argument("model_dir")
    _common(p)
    return parser


def _sentences(args, spec):
    from .pipeline import sentences_from_file, sentences_from_split

    if args.text_file:
        return sentences_from_file(args.text_file)
    return sentences_from_split(spec, args.data_root, args.split)


def _write_tsv(path, rows) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for sid, gloss in rows:
            f.write(f"{sid}\t{gloss}\n")


def cmd_text2gloss(args) -> None:
    from .t2g.model import Text2Gloss

    t2g = Text2Gloss(args.model_dir, device=args.device)
    sentences = _sentences(args, t2g.spec)
    hyps = t2g([s.text for s in sentences])
    _write_tsv(args.out, [(s.id, h) for s, h in zip(sentences, hyps)])
    logger.info("Wrote %d gloss sequences -> %s", len(hyps), args.out)


def cmd_stitch(args) -> None:
    from . import pipeline
    from .dictionary import load_or_build

    spec = get_dataset(args.dataset)
    if args.text_file and (args.mode == "best_case" or args.glosses == "gt"):
        raise SystemExit("best_case and --glosses gt need the test videos: use --split, not --text-file")
    if args.glosses == "t2g" and not args.t2g:
        raise SystemExit("--glosses t2g needs --t2g MODEL_DIR (or pass --glosses gt / a TSV)")

    # 1. sentences and their glosses
    sentences = _sentences(args, spec)
    if args.glosses == "gt":
        for s in sentences:
            s.glosses = list(s.gt_glosses)
    elif args.glosses == "t2g":
        from .t2g.model import Text2Gloss

        t2g = Text2Gloss(args.t2g, device=args.device)
        if t2g.spec.name != spec.name:
            raise SystemExit(f"--t2g was trained on {t2g.spec.name}, not {spec.name}")
        for s, h in zip(sentences, t2g([s.text for s in sentences])):
            s.glosses = spec.normalize_glosses(h)
        del t2g
    else:
        table = pipeline.read_gloss_file(args.glosses, spec)
        absent = [s.id for s in sentences if s.id not in table]
        if absent:
            raise SystemExit(f"{len(absent)} sentences have no entry in {args.glosses}, e.g. {absent[:3]}")
        for s in sentences:
            s.glosses = table[s.id]

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    _write_tsv(out / "glosses.tsv", [(s.id, " ".join(s.glosses)) for s in sentences])
    # 2. sign dictionary (built on first use), and a mapping for glosses it lacks
    split = "test" if args.text_file else args.split
    dictionary = load_or_build(spec, args.mode, args.data_root, args.annotations, split)
    oov_map = pipeline.resolve_oov(sentences, dictionary, spec, embed=not args.no_embed, device=args.device)
    # 3. look up each gloss's sign and stitch them into one LMDB record per sentence
    lmdb_path = pipeline.stitch_sentences(sentences, dictionary, spec, out, split=split, oov_map=oov_map)
    print(f"\n### Stitched LMDB: {lmdb_path}\n###   next: signspark-retrieval generate {out}")


def cmd_generate(args) -> None:
    from .signspark import generate

    if not args.signspark or not (Path(args.signspark) / "sample.py").exists():
        raise SystemExit("--signspark must point at the SignSparK repo (or set $SIGNSPARK_DIR)")
    if not args.ckpt_dir:
        raise SystemExit("--ckpt-dir is required (or set $SIGNSPARK_CKPT_DIR)")
    out = generate(args.run_dir, args.signspark, args.ckpt_dir, policy=args.keyframes, python=args.python)
    print(f"\n### SignSparK LMDB: {out}")


def cmd_t2g_train(args) -> None:
    from .t2g.train import load_config, train

    train(load_config(args.config), args.data_root, args.out, device=args.device)


def cmd_t2g_test(args) -> None:
    from .t2g.train import test

    test(args.model_dir, args.data_root, None, device=args.device)


COMMANDS = {
    "text2gloss": cmd_text2gloss,
    "stitch": cmd_stitch,
    "generate": cmd_generate,
    "t2g-train": cmd_t2g_train,
    "t2g-test": cmd_t2g_test,
}


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args = build_parser().parse_args(argv)
    COMMANDS[args.command](args)


if __name__ == "__main__":
    main()
