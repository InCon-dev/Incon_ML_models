"""Install the pinned MediaPipe browser runtime and models for the collector."""

import hashlib
import io
import ssl
import tarfile
import tempfile
from pathlib import Path
from urllib.request import urlopen


ASSET_PREFIX = "/landmark-assets/v1/"
ASSET_DIR = Path(__file__).resolve().parent / "webcam" / ASSET_PREFIX.strip("/")
VISION_VERSION = "0.10.32"
VISION_PACKAGE = (
    f"https://registry.npmjs.org/@mediapipe/tasks-vision/-/tasks-vision-{VISION_VERSION}.tgz",
    "b362a2b56aafcce7857047c25dc8fd69612fd8e75018e264717d24290e7815c1",
)
RUNTIME_FILES = ("vision_bundle.mjs", "wasm/vision_wasm_internal.js", "wasm/vision_wasm_internal.wasm",
                 "wasm/vision_wasm_nosimd_internal.js", "wasm/vision_wasm_nosimd_internal.wasm")
MODEL_ROOT = "https://storage.googleapis.com/mediapipe-models"
DOWNLOAD_ASSETS = {
    "hand_landmarker.task": (f"{MODEL_ROOT}/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task",
                             "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"),
    "pose_landmarker_lite.task": (f"{MODEL_ROOT}/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task",
                                  "59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a"),
    "face_landmarker.task": (f"{MODEL_ROOT}/face_landmarker/face_landmarker/float16/1/face_landmarker.task",
                             "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"),
    "LICENSE.txt": ("https://www.apache.org/licenses/LICENSE-2.0.txt",
                    "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30"),
}
ASSETS = {name: {".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm",
                 ".task": "application/octet-stream", ".txt": "text/plain"}[Path(name).suffix]
          for name in (*RUNTIME_FILES, *DOWNLOAD_ASSETS)}


def download(url, checksum):
    system_certs = Path("/etc/ssl/cert.pem")
    context = ssl.create_default_context(cafile=str(system_certs) if system_certs.is_file() else None)
    with urlopen(url, timeout=30, context=context) as response:
        content = response.read()
    if hashlib.sha256(content).hexdigest() != checksum:
        raise ValueError(f"Checksum mismatch for {url}.")
    return content


def prepare_assets():
    ASSET_DIR.mkdir(parents=True, exist_ok=True)
    if all((ASSET_DIR / name).is_file() for name in ASSETS):
        return
    with tempfile.TemporaryDirectory(dir=ASSET_DIR) as temporary:
        staged = Path(temporary)
        if not all((ASSET_DIR / name).is_file() for name in RUNTIME_FILES):
            with tarfile.open(fileobj=io.BytesIO(download(*VISION_PACKAGE)), mode="r:gz") as archive:
                for name in RUNTIME_FILES:
                    path = staged / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(f"package/{name}") as member:
                        path.write_bytes(member.read())
        for name, source in DOWNLOAD_ASSETS.items():
            if not (ASSET_DIR / name).is_file():
                (staged / name).write_bytes(download(*source))
        for name in ASSETS:
            if (staged / name).is_file():
                destination = ASSET_DIR / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                (staged / name).replace(destination)


if __name__ == "__main__":
    prepare_assets()
    print(f"Landmark assets are ready in {ASSET_DIR}")
