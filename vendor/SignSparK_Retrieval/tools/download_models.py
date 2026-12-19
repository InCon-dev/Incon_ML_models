#!/usr/bin/env python3
"""Download T2G models, isolated-sign annotations and paper predictions from the HF Hub.

    python tools/download_models.py                      # everything needed to run the pipeline
    python tools/download_models.py --base               # + trimmed MBart, only needed to train T2G

Layout under --dest (default ./checkpoints):

    t2g/<dataset>/          fine-tuned T2G model (pass to --t2g)
    annotations/            <prefix>.{train,dev,test} isolated-sign spans (+ phoenix_iso_signers.tsv)
    predictions/<dataset>/  the paper's T2G outputs, {dev,test}_pres.txt
    base/<dataset>/         trimmed mbart-large-cc25 (--base only)
"""

import argparse
import os
from pathlib import Path

DEFAULT_REPO_ID = "LionelLow/SignSparK_Retrieval"
DATASETS = ["PHOENIX-2014T", "CSL-Daily"]


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo-id", default=os.getenv("SIGNSPARK_RETRIEVAL_REPO", DEFAULT_REPO_ID))
    parser.add_argument("--datasets", nargs="+", default=DATASETS, choices=DATASETS)
    parser.add_argument("--dest", default=os.getenv("SIGNSPARK_T2G_DIR", "./checkpoints"))
    parser.add_argument("--base", action="store_true", help="also fetch the trimmed MBart base models (~1.5 GB each)")
    args = parser.parse_args()

    from huggingface_hub import snapshot_download

    prefixes = {"PHOENIX-2014T": "phoenix_iso", "CSL-Daily": "csl_iso"}
    patterns = []
    for name in args.datasets:
        patterns += [f"t2g/{name}/*", f"predictions/{name}/*", f"annotations/{prefixes[name]}.*",
                     f"annotations/{prefixes[name]}_signers.tsv"]
        if args.base:
            patterns.append(f"base/{name}/*")

    dest = Path(args.dest)
    dest.mkdir(parents=True, exist_ok=True)
    snapshot_download(repo_id=args.repo_id, local_dir=str(dest), allow_patterns=patterns)
    print(f"### Done -> {dest.resolve()}")


if __name__ == "__main__":
    main()
