"""Download the canonical Lanfrica image folders and build a clean image dataset."""

import argparse
import csv
import hashlib
import json
import os
import random
import re
import shutil
import string
import struct
import tempfile
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps

REPO = "Lanfrica/sign-to-speech-for-sign-language-understanding-a-case-study-of-nigerian-sign-language"
REVISION = "32aa54e8cc40cd93cadfeb5c99c21f558c00190a"
EXPECTED_IMAGES = 4815
EXPECTED_CLASSES = 137
FORMATS = {".jpg", ".jpeg", ".png"}


def download(target, workers):
    from huggingface_hub import HfApi, get_token, hf_hub_download
    from huggingface_hub.errors import HfHubHTTPError

    token = get_token()
    if not token:
        raise ValueError("No Hugging Face login. Run the camera environment's 'hf auth login'.")
    args = dict(repo_id=REPO, repo_type="dataset", revision=REVISION, local_dir=target, token=token)

    def fetch(name):
        return hf_hub_download(filename=name, **args)

    for attempt in range(5):
        try:
            info = HfApi().dataset_info(REPO, revision=REVISION, token=token)
            names = [entry.rfilename for entry in info.siblings
                     if entry.rfilename.startswith("dataset/images/")
                     and entry.rfilename.endswith(".jpg")
                     and len(entry.rfilename.split("/")) == 4]
            if info.sha != REVISION or len(names) != EXPECTED_IMAGES:
                raise ValueError("The Hub's canonical photo list does not match the pinned release.")
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for done, _ in enumerate(pool.map(fetch, names), 1):
                    if done % 500 == 0:
                        print(f"{done}/{EXPECTED_IMAGES} photos available locally", flush=True)
            break
        except HfHubHTTPError as error:
            response = error.response
            if response is None or response.status_code != 429 or attempt == 4:
                raise
            seconds = response.headers.get("Retry-After", "")
            reset = re.search(r";\s*t=(\d+)", response.headers.get("RateLimit", ""))
            delay = int(seconds) if seconds.isdecimal() else int(reset[1]) if reset else 60
            print(f"Hugging Face rate limit: retrying in {delay + 1} seconds. Completed files will be reused.", flush=True)
            time.sleep(delay + 1)
    images = target / "dataset/images"
    files = [p for p in images.glob("*/*.jpg") if p.is_file()]
    classes = {p.parent.name for p in files}
    if len(files) != EXPECTED_IMAGES or len(classes) != EXPECTED_CLASSES:
        raise ValueError(f"Expected {EXPECTED_IMAGES} photos in {EXPECTED_CLASSES} classes, found {len(files)} in {len(classes)}. Check the download directory before cleaning.")
    print(f"{len(files)} photos in {len(classes)} classes: {images}")


def write_csv(path, headers, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(headers)
        out.writerows(rows)


def pixel_hash(path):
    # Hash decoded, correctly oriented pixels, so metadata-only differences do not count.
    with Image.open(path) as raw:
        img = ImageOps.exif_transpose(raw).convert("RGB")
        return hashlib.sha256(struct.pack(">II", *img.size) + img.tobytes()).hexdigest()


def prepare(source, output, seed, val_fraction, alphabet_only):
    source, output = source.resolve(), output.resolve()
    if output.exists():
        raise ValueError(f"Output already exists: {output}. Use a fresh directory.")
    if not source.is_dir() or output.is_relative_to(source):
        raise ValueError("Use an existing input directory and a separate output directory.")
    groups = defaultdict(list)
    for path in sorted(source.glob("*/*")):
        if not path.is_file() or path.suffix.casefold() not in FORMATS:
            continue
        label = path.parent.name
        if alphabet_only and label not in set(string.ascii_uppercase):
            continue
        if not path.resolve().is_relative_to(source):
            raise ValueError(f"Image points outside the input: {path}")
        try:
            groups[pixel_hash(path)].append((label, path))
        except (OSError, ValueError) as error:
            raise ValueError(f"Could not decode {path}: {error}") from error
    labels = defaultdict(list)
    removed = []
    for digest, entries in groups.items():
        if len({label for label, _ in entries}) > 1:
            removed.extend((p.relative_to(source), label, digest, "conflicting_labels", "")
                           for label, p in entries)
            continue
        label, keep = entries[0]
        labels[label].append((digest, keep))
        removed.extend((p.relative_to(source), label, digest, "identical_pixels", keep.relative_to(source))
                       for label, p in entries[1:])
    if len(labels) < 2:
        raise ValueError("Need at least two classes after deduplication; check the input folder.")
    singletons = sorted(label for label, images in labels.items() if len(images) < 2)
    if singletons:
        raise ValueError(f"Need at least two unique images per class to split: {singletons}")
    output.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    rows = []
    by_label = {}
    with tempfile.TemporaryDirectory(prefix=".prepare-", dir=output.parent) as tmp:
        stage = Path(tmp) / "ready"
        stage.mkdir()
        for label, images in sorted(labels.items()):
            rng.shuffle(images)
            n_val = max(1, min(len(images) - 1, round(len(images) * val_fraction)))
            by_label[label] = {"train": len(images) - n_val, "val": n_val}
            dest = stage / "images" / label
            dest.mkdir(parents=True)
            for i, (digest, original) in enumerate(images):
                copy = dest / (digest + original.suffix.lower())
                shutil.copyfile(original, copy)
                rows.append((copy.relative_to(stage), label, "val" if i < n_val else "train", digest))
        write_csv(stage / "images.csv", ("file_path", "label", "split", "pixel_sha256"), rows)
        write_csv(stage / "excluded.csv", ("source_path", "label", "pixel_sha256", "reason", "keeper_source_path"), removed)
        summary = {
            "input_images": sum(map(len, groups.values())),
            "unique_images_kept": len(rows),
            "excluded": dict(Counter(row[3] for row in removed)),
            "classes": len(labels),
            "split_counts": dict(Counter(row[2] for row in rows)),
            "by_label": by_label,
            "split_method": "stratified by label after exact decoded-pixel deduplication; signer IDs unknown",
            "seed": seed,
            "validation_fraction": val_fraction,
        }
        (stage / "audit.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        if output.exists():
            raise ValueError(f"Output already exists: {output}. Use a fresh directory.")
        stage.rename(output)
    print(json.dumps({k: v for k, v in summary.items() if k != "by_label"}, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    fetch = subs.add_parser("download")
    fetch.add_argument("--target", type=Path, required=True)
    fetch.add_argument("--workers", type=int, default=8, choices=range(1, 25), metavar="N",
                       help="number of parallel downloads (1 to 24)")
    clean = subs.add_parser("clean")
    clean.add_argument("--images", type=Path, required=True, help="directory containing one folder per class")
    clean.add_argument("--output", type=Path, required=True)
    clean.add_argument("--seed", type=int, default=2026)
    clean.add_argument("--val-fraction", type=float, default=0.2)
    clean.add_argument("--alphabet-only", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "download":
            # HTTP avoids a separate Xet token API request per small file on this Hub client.
            os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
            from huggingface_hub.errors import GatedRepoError

            try:
                download(args.target, args.workers)
            except GatedRepoError:
                parser.exit(1, "The logged-in account could not access Lanfrica. Check the dataset access approval and token scope.\n")
        else:
            if not 0 < args.val_fraction < 1:
                parser.error("--val-fraction must be between 0 and 1.")
            prepare(args.images, args.output, args.seed, args.val_fraction, args.alphabet_only)
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
