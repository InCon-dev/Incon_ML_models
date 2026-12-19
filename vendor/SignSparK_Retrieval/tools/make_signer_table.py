#!/usr/bin/env python3
"""Write annotations/phoenix_iso_signers.tsv (video<TAB>signer) from the PHOENIX-2014T corpus files.

    python tools/make_signer_table.py --dataset PHOENIX-2014T --corpus-dir <PHOENIX>/annotations/manual --out checkpoints/annotations
"""
import argparse
import csv
from pathlib import Path

PHOENIX_SPLITS = ("train", "dev", "test")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dataset", required=True, choices=["PHOENIX-2014T"])
    p.add_argument("--corpus-dir", required=True, help="folder with PHOENIX-2014-T.<split>.corpus.csv")
    p.add_argument("--out", required=True, help="annotations folder to write phoenix_iso_signers.tsv into")
    args = p.parse_args()

    table = {}
    for split in PHOENIX_SPLITS:
        path = Path(args.corpus_dir) / f"PHOENIX-2014-T.{split}.corpus.csv"
        with open(path, encoding="utf-8") as f:
            for row in csv.DictReader(f, delimiter="|"):
                table[row["name"]] = row["speaker"]
    out = Path(args.out) / "phoenix_iso_signers.tsv"
    out.write_text("".join(f"{v}\t{s}\n" for v, s in sorted(table.items())), encoding="utf-8")
    print(f"{len(table)} videos, {len(set(table.values()))} signers -> {out}")


if __name__ == "__main__":
    main()
