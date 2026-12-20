"""Stage only the collection website and its cloud API for a Vercel deployment."""

import json
import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parent
STAGING = ROOT.parent / ".runtime" / "collector-deploy"


def main():
    STAGING.mkdir(parents=True, exist_ok=True)
    (STAGING / "webcam").mkdir(exist_ok=True)
    for name in ("alphabet_collection.py", "phone_access.py", "recordings.py", "webcam_demo.py"):
        shutil.copyfile(ROOT / name, STAGING / name)
    shutil.copyfile(ROOT / "cloud_app.py", STAGING / "app.py")
    shutil.copyfile(ROOT / "requirements-cloud.txt", STAGING / "requirements.txt")
    for name in ("index.html", "app.js", "style.css", "collection.html", "collection.js", "collection.css"):
        shutil.copyfile(ROOT / "webcam" / name, STAGING / "webcam" / name)
    (STAGING / ".python-version").write_text("3.12\n", encoding="utf-8")
    (STAGING / "vercel.json").write_text(json.dumps({
        "framework": "flask", "functions": {"app.py": {"maxDuration": 60, "includeFiles": "webcam/**"}},
    }, indent=2) + "\n", encoding="utf-8")
    (STAGING / ".vercelignore").write_text(".env*\n.vercel/\n__pycache__/\n", encoding="utf-8")
    print(f"Collector deployment source staged in {STAGING}")


if __name__ == "__main__":
    main()
