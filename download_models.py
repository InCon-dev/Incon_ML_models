"""Resume the pinned downloads using system curl, then verify every asset."""

import argparse
import hashlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def matches(path, spec):
    if not path.is_file() or path.stat().st_size != spec["size"]:
        return False
    algorithm = spec["hash_algorithm"]
    digest = hashlib.new("sha1" if algorithm == "git-blob-sha1" else algorithm)
    if algorithm == "git-blob-sha1":
        digest.update(f"blob {spec['size']}\0".encode())
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest() == spec["hash"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", type=int, default=1, choices=range(1, 5))
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / "model-manifest.json").read_text())

    def download(spec):
        target = root / spec["path"]
        if matches(target, spec):
            print(f"Already verified: {spec['path']}", flush=True)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".part")
        if not matches(partial, spec):
            print(f"Downloading {spec['path']} ({spec['size']:,} bytes)", flush=True)
            subprocess.run(
                ["curl", "--fail", "--silent", "--show-error", "--location",
                 "--connect-timeout", "30", "--retry", "3",
                 "--continue-at", "-", spec["url"], "--output", str(partial)],
                check=True,
            )
        if not matches(partial, spec):
            raise SystemExit(f"Checksum mismatch: {partial}. Download not promoted.")
        partial.replace(target)
        print(f"Downloaded and verified: {spec['path']}", flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(download, sorted(manifest["files"], key=lambda s: -s["size"])))
    subprocess.run([sys.executable, str(root / "verify_downloads.py")], check=True)


if __name__ == "__main__":
    main()
