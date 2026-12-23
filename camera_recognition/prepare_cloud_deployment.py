"""Stage only the collection website and its cloud API for a Vercel deployment."""

import json
import shutil
from pathlib import Path

from prepare_landmark_assets import ASSET_DIR, ASSET_PREFIX, prepare_assets


ROOT = Path(__file__).resolve().parent
STAGING = ROOT.parent / ".runtime" / "collector-deploy"


def main():
    prepare_assets()
    STAGING.mkdir(parents=True, exist_ok=True)
    (STAGING / "webcam").mkdir(exist_ok=True)
    for name in ("alphabet_collection.py", "phone_access.py", "recordings.py", "webcam_demo.py", "prepare_landmark_assets.py"):
        shutil.copyfile(ROOT / name, STAGING / name)
    shutil.copyfile(ROOT / "cloud_app.py", STAGING / "app.py")
    shutil.copyfile(ROOT / "requirements-cloud.txt", STAGING / "requirements.txt")
    for name in ("index.html", "app.js", "style.css", "collection.html", "collection.js", "collection.css",
                 "landmark-preview.mjs", "landmark-engine.mjs", "hand-stability.mjs", "landmark-worker.js",
                 "face-engine.mjs", "face-extract.mjs", "face-worker.js"):
        shutil.copyfile(ROOT / "webcam" / name, STAGING / "webcam" / name)
    shutil.copytree(ASSET_DIR, STAGING / "public" / ASSET_PREFIX.strip("/"), dirs_exist_ok=True)
    (STAGING / ".python-version").write_text("3.12\n", encoding="utf-8")
    (STAGING / "vercel.json").write_text(json.dumps({
        "framework": "flask", "functions": {"app.py": {"maxDuration": 60, "includeFiles": "webcam/**"}},
        "headers": [{"source": f"{ASSET_PREFIX}:asset*", "headers": [
            {"key": "Cache-Control", "value": "public, max-age=31536000, immutable"}]}],
    }, indent=2) + "\n", encoding="utf-8")
    (STAGING / ".vercelignore").write_text(".env*\n.vercel/\n__pycache__/\n", encoding="utf-8")
    print(f"Collector deployment source staged in {STAGING}")


if __name__ == "__main__":
    main()
