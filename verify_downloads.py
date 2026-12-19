"""Verify pinned model downloads without loading or executing model files."""

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path


def main():
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / "model-manifest.json").read_text())
    results = []
    for spec in manifest["files"]:
        path = root / spec["path"]
        result = {"path": spec["path"], "ok": False}
        if not path.is_file():
            result["error"] = "File missing"
        elif path.stat().st_size != spec["size"]:
            result["error"] = "File size mismatch"
            result["actual_size"] = path.stat().st_size
        else:
            algorithm = spec["hash_algorithm"]
            digest = hashlib.new("sha1" if algorithm == "git-blob-sha1" else algorithm)
            if algorithm == "git-blob-sha1":
                digest.update(f"blob {spec['size']}\0".encode())
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(8 * 1024 * 1024), b""):
                    digest.update(block)
            result.update(
                actual_hash=digest.hexdigest(),
                size=spec["size"],
                ok=digest.hexdigest() == spec["hash"],
            )
            if not result["ok"]:
                result["error"] = "Checksum mismatch"
        print(f"{'PASS' if result['ok'] else 'FAIL'} {spec['path']}")
        results.append(result)

    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "all_files_verified": all(item["ok"] for item in results),
        "weights_loaded": False,
        "inference_tested": False,
        "training_started": False,
        "files": results,
    }
    report_path = root / "reports" / "download-verification.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2) + "\n")
    raise SystemExit(0 if report["all_files_verified"] else 1)


if __name__ == "__main__":
    main()
