"""Vercel collector with a private Hugging Face dataset as its durable ledger."""

import hashlib
import io
import json
import logging
import os
import re
import tempfile
import time
from email.message import Message
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

# The function filesystem is read-only except for /tmp, including the default Xet cache.
if os.environ.get("VERCEL"):
    os.environ.setdefault("HF_HOME", "/tmp/nsl-hf")
    os.environ.setdefault("HF_XET_CACHE", "/tmp/nsl-hf/xet")
os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

import httpx
from flask import Flask, Response, request
from huggingface_hub import CommitOperationAdd, HfApi, hf_hub_download, hf_hub_url
from huggingface_hub.errors import HfHubHTTPError
from huggingface_hub.utils import hf_raise_for_status

from alphabet_collection import AlphabetCollection, MEDIA, MAX_PHOTO, MAX_VIDEO, signer_ids, valid_id
from phone_access import PhoneAccess
from recordings import CLIP_ID
from webcam_demo import DemoHandler, DemoServer, ROOT, STATIC

CHUNK_BYTES = 3 * 1024 * 1024
INDEX = ".collector-index.json"
REGISTRIES = {".phone-access.json", ".review-access.json"}
METADATA = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}/(?:protocol\.json|labels\.csv)")
ASSETS = {path: ((ROOT / "webcam" / name).read_bytes(), mime) for path, (name, mime) in STATIC.items()}
app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = CHUNK_BYTES + 65536
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("werkzeug").setLevel(logging.WARNING)


def response(body, mime, status=200, *, download=None, cookie=None):
    reply = Response(body, status=status, content_type=mime)
    reply.headers.update({
        "Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer", "Cross-Origin-Resource-Policy": "same-origin",
        "Permissions-Policy": "camera=(self), microphone=()",
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    })
    if download:
        reply.headers["Content-Disposition"] = f'attachment; filename="{download}"'
    if cookie:
        reply.headers["Set-Cookie"] = cookie
    return reply


def error(message, status):
    return response(json.dumps({"error": message}), "application/json", status)


class HubStore:
    def __init__(self):
        self.token = os.environ["HF_TOKEN"]
        self.repo = os.environ["NSL_HF_DATASET"]
        self.bucket = os.environ["NSL_HF_BUCKET"]
        self.api = HfApi(token=self.token)

    def download(self, path, revision, cache):
        return Path(hf_hub_download(self.repo, path, repo_type="dataset", revision=revision,
                                    token=self.token, cache_dir=cache))

    def snapshot(self, root, cache):
        # A resolver response identifies the exact commit whose index it served.
        # This avoids exhausting the lower API request quota during phone progress polls.
        reply = httpx.get(hf_hub_url(self.repo, INDEX, repo_type="dataset"),
                          headers={"Authorization": f"Bearer {self.token}"},
                          follow_redirects=True, timeout=20)
        hf_raise_for_status(reply)
        revision = next((item.headers["x-repo-commit"] for item in [*reply.history, reply]
                         if "x-repo-commit" in item.headers), None)
        if not revision:
            raise ValueError("Missing collection revision.")
        index = reply.json()
        for name, content in index.items():
            if name not in REGISTRIES and not METADATA.fullmatch(name):
                raise ValueError("Invalid cloud ledger entry.")
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="")
        return revision, index

    def commit(self, root, revision, old_index):
        index = {}
        operations = []
        for path in root.rglob("*"):
            if not path.is_file():
                continue
            name = path.relative_to(root).as_posix()
            if name in REGISTRIES or METADATA.fullmatch(name):
                with path.open(encoding="utf-8", newline="") as file:
                    index[name] = file.read()
                if old_index.get(name) == index[name]:
                    continue
            operations.append(CommitOperationAdd(path_in_repo=name, path_or_fileobj=path))
        if not operations:
            return
        operations.append(CommitOperationAdd(path_in_repo=INDEX, path_or_fileobj=json.dumps(index).encode()))
        self.api.create_commit(self.repo, operations, repo_type="dataset", parent_commit=revision,
                               commit_message="Update NSL collection ledger")

    def stage(self, key, payload):
        self.api.batch_bucket_files(self.bucket, add=[(payload, key)])

    def assemble(self, keys, directory):
        paths = [directory / f"part-{part}" for part in range(len(keys))]
        self.api.download_bucket_files(self.bucket, list(zip(keys, paths)), raise_on_missing_files=True)
        blocks = [path.read_bytes() for path in paths]
        if any(len(block) != CHUNK_BYTES for block in blocks[:-1]) or not 0 < len(blocks[-1]) <= CHUNK_BYTES:
            raise ValueError("One or more upload parts are incomplete. Try saving again.")
        return b"".join(blocks)

    def cleanup(self, keys):
        if keys:
            try:
                self.api.batch_bucket_files(self.bucket, delete=keys)
            except Exception:
                logging.warning("Could not clean temporary upload parts")


class CloudCollection(AlphabetCollection):
    def __init__(self, root, store, revision, cache):
        super().__init__(root)
        self.store, self.head, self.cache = store, revision, cache

    def revision(self, batch):
        digest = hashlib.sha256()
        for name in ("protocol.json", "labels.csv"):
            path = self.batch(batch) / name
            digest.update(path.read_bytes() if path.is_file() else b"")
            digest.update(b"\0")
        return digest.hexdigest()

    def media(self, batch, sample):
        row = next((row for row in self.rows(batch) if row["sample_id"] == sample), None)
        if not row:
            raise ValueError("This sample does not exist in this batch.")
        name = Path(row["file_path"])
        if name.is_absolute() or ".." in name.parts or name.parts[0] != "media":
            raise ValueError("Invalid media entry.")
        path = self.store.download(f"{batch}/{name.as_posix()}", self.head, self.cache)
        mime = next(mime for mime, (_, ext) in MEDIA.items() if ext == name.suffix)
        return path.read_bytes(), mime


class CloudServer(DemoServer):
    def __init__(self, collection):
        self.public_origin = os.environ["NSL_PUBLIC_ORIGIN"].rstrip("/")
        self.review_origin = self.public_origin
        self.hosts = {urlsplit(self.public_origin).netloc}
        self.admin_hash = os.environ["NSL_ADMIN_TOKEN_SHA256"]
        self.collection = collection
        self.phone_access = PhoneAccess(collection.root / ".phone-access.json", collection)
        self.reviewer_access = PhoneAccess(collection.root / ".review-access.json", collection, role="reviewer")
        self.assets = ASSETS

    @staticmethod
    def scoped_state(state, identity):
        return {**DemoServer.scoped_state(state, identity), "upload_chunk_bytes": CHUNK_BYTES}


class CloudHandler(DemoHandler):
    def __init__(self, server, payload, store, directory):
        self.server = server
        self.path = request.full_path
        self.headers = Message()
        for name, value in request.headers.items():
            self.headers[name] = value
        if request.path in ("/api/collection/take", "/api/collection/chunk") and "X-NSL-Capture" in request.headers:
            fields = json.loads(unquote(request.headers["X-NSL-Capture"]))
            if not isinstance(fields, dict) or "batch" in fields or any(not isinstance(value, (str, int)) for value in fields.values()):
                raise ValueError("Invalid capture metadata.")
            self.path = request.path + "?" + urlencode({"batch": request.args.get("batch", "batch01"), **fields})
        self.rfile = io.BytesIO(payload)
        self.store = store
        self.directory = directory
        self.cleanup_keys = []
        self.result = None

    def log_error(self, *_):
        logging.warning("Collector request failed")

    def reply(self, body, mime, status=200, *, download=None, cookie=None):
        if status == 200 and urlsplit(self.path).path == "/api/collection/media":
            parts = (len(body) + CHUNK_BYTES - 1) // CHUNK_BYTES
            part = int(request.args.get("part", "0"))
            if not 0 <= part < parts:
                self.result = error("Invalid media part.", 400)
                return
            self.result = response(body[part * CHUNK_BYTES:(part + 1) * CHUNK_BYTES], mime, status)
            self.result.headers["X-NSL-Media-Parts"] = str(parts)
        else:
            self.result = response(body, mime, status, download=download, cookie=cookie)

    def upload_keys(self, data, identity):
        batch = valid_id(data.get("batch"), "Batch ID")
        signer = valid_id(data.get("signer_id"), "Signer ID")
        sample = data.get("sample_id", "")
        if not CLIP_ID.fullmatch(sample):
            raise ValueError("Invalid capture ID.")
        config = self.server.collection.config(batch)
        if not config or signer not in signer_ids(config):
            raise ValueError("This signer is not assigned to the batch.")
        if config.get("plan_pending"):
            raise ValueError("Wait for the reviewer to confirm the collection plan before capturing.")
        if identity["role"] != "coordinator" and (identity["role"] != "signer" or
                (identity["batch"], identity["signer_id"]) != (batch, signer)):
            raise PermissionError("This link cannot upload for that signer.")
        parts = int(data.get("parts", "0"))
        if not 2 <= parts <= (MAX_VIDEO + CHUNK_BYTES - 1) // CHUNK_BYTES:
            raise ValueError("Invalid number of upload parts.")
        return [f"staging/{batch}/{signer}/{sample}/{part:02d}" for part in range(parts)]

    def collection_request(self, target, *, write):
        data = {key: values[0] for key, values in parse_qs(target.query, keep_blank_values=True, max_num_fields=16).items()}
        endpoint = target.path.rsplit("/", 1)[-1]
        if write and (endpoint == "chunk" or (endpoint == "take" and "parts" in data)):
            try:
                identity = self.identity()
                if identity["role"] == "locked":
                    self.json_reply({"error": "Open your private access link first."}, 401)
                    return
                keys = self.upload_keys(data, identity)
                if endpoint == "chunk":
                    part = int(data.get("part", "-1"))
                    length = self.content_length()
                    if not 0 <= part < len(keys) or not 0 < length <= CHUNK_BYTES or (
                            part < len(keys) - 1 and length != CHUNK_BYTES):
                        raise ValueError("Invalid upload part.")
                    payload = self.rfile.read(length)
                    if len(payload) != length:
                        raise ValueError("Incomplete upload part.")
                    self.store.stage(keys[part], payload)
                    self.json_reply({"saved": True})
                    return
                mime = self.headers.get_content_type()
                if mime not in MEDIA:
                    raise ValueError("Invalid capture format.")
                # A retry after a successful commit may arrive after the temporary parts were removed.
                existing = next((row for row in self.server.collection.rows(data["batch"])
                                 if row["sample_id"] == data["sample_id"]), None)
                payload = b"retry" if existing else self.store.assemble(keys, self.directory)
                if len(payload) > (MAX_PHOTO if mime == "image/jpeg" else MAX_VIDEO):
                    raise ValueError("The capture exceeds its size limit.")
                self.rfile = io.BytesIO(payload)
                if "Content-Length" in self.headers:
                    del self.headers["Content-Length"]
                self.headers["Content-Length"] = str(len(payload))
                self.cleanup_keys = keys
            except PermissionError as exc:
                self.json_reply({"error": str(exc)}, 403)
                return
            except (ValueError, FileNotFoundError) as exc:
                self.json_reply({"error": str(exc)}, 400)
                return
        super().collection_request(target, write=write)


def is_conflict(exc):
    status = exc.response.status_code if exc.response is not None else None
    return status in (409, 412) or (status == 400 and "parent commit" in str(exc).lower())


@app.route("/", defaults={"path": ""}, methods=["GET", "POST"])
@app.route("/<path:path>", methods=["GET", "POST"])
def dispatch(path):
    target = "/" + path
    origin = os.environ.get("NSL_PUBLIC_ORIGIN", "").rstrip("/")
    if target == "/healthz":
        return response(b'{"status":"ok"}', "application/json")
    if request.host != urlsplit(origin).netloc:
        return error("Open the collector at its published address.", 403)
    if request.method == "GET" and target in {"/", "/collect", "/style.css", "/collection.js", "/collection.css"}:
        return response(*ASSETS["/collect" if target == "/" else target])
    if request.method == "GET" and target == "/favicon.ico":
        return response(b"", "image/x-icon", 204)
    if not target.startswith(("/api/collection/", "/api/phone/")):
        return error("Page not found.", 404)
    if request.method == "POST" and request.headers.get("Origin") != origin:
        return error("Open the collector to make this request.", 403)
    try:
        store = HubStore()
        payload = request.get_data()
        for attempt in range(5):
            with tempfile.TemporaryDirectory(prefix="nsl-cloud-") as temp:
                directory = Path(temp)
                root = directory / "ledger"
                root.mkdir()
                cache = directory / "hub"
                revision, index = store.snapshot(root, cache)
                collection = CloudCollection(root, store, revision, cache)
                handler = CloudHandler(CloudServer(collection), payload, store, directory)
                if request.method == "GET":
                    handler.do_GET()
                else:
                    handler.do_POST()
                    if handler.result.status_code < 300:
                        try:
                            store.commit(root, revision, index)
                        except HfHubHTTPError as exc:
                            if is_conflict(exc) and attempt < 4:
                                time.sleep(0.1 * (attempt + 1))
                                continue
                            raise
                        store.cleanup(handler.cleanup_keys)
                return handler.result
    except HfHubHTTPError as exc:
        logging.warning("Hugging Face request failed (HTTP %s)", exc.response.status_code)
        return error("Hugging Face storage is temporarily unavailable. Your draft is still available to retry.", 503)
    except (OSError, ValueError, KeyError, httpx.HTTPError) as exc:
        logging.warning("Cloud collector operation failed (%s, errno=%s)", type(exc).__name__, getattr(exc, "errno", None))
        return error("Could not read or save the collection. Try again.", 503)
    return error("Collection changed while saving. Try again.", 409)
