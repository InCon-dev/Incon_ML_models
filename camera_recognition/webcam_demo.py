"""Serve a local webcam test page for the trained NSL camera checkpoint."""

import argparse
import csv
import io
import json
import os
import re
import secrets
import ssl
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from PIL import Image, UnidentifiedImageError

from alphabet_collection import ANNOTATION_FIELDS, FACE_FIELDS, AlphabetCollection, MAX_PHOTO, MAX_VIDEO, MEDIA as COLLECTION_MEDIA, dataset_type, signer_ids
from phone_access import TOKEN, PhoneAccess
from prepare_landmark_assets import ASSET_DIR, ASSET_PREFIX, ASSETS as LANDMARK_ASSETS
from recordings import MAX_BYTES, MAX_SECONDS, SUFFIXES, RecordingStore

ROOT = Path(__file__).resolve().parent
CHECKPOINT = ROOT.parent / "outputs/lanfrica-camera/best.pt"
RECORDINGS = ROOT.parent / "data/raw/own-nsl-test"
COLLECTION = ROOT.parent / "data/raw/nsl-alphabet"
MAX_FRAME = 384 * 1024
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/collect": ("collection.html", "text/html; charset=utf-8"),
    "/collection.js": ("collection.js", "text/javascript; charset=utf-8"),
    "/collection.css": ("collection.css", "text/css; charset=utf-8"),
    "/landmark-preview.mjs": ("landmark-preview.mjs", "text/javascript; charset=utf-8"),
    "/landmark-engine.mjs": ("landmark-engine.mjs", "text/javascript; charset=utf-8"),
    "/hand-stability.mjs": ("hand-stability.mjs", "text/javascript; charset=utf-8"),
    "/landmark-worker.js": ("landmark-worker.js", "text/javascript; charset=utf-8"),
    "/face-engine.mjs": ("face-engine.mjs", "text/javascript; charset=utf-8"),
    "/face-extract.mjs": ("face-extract.mjs", "text/javascript; charset=utf-8"),
    "/face-worker.js": ("face-worker.js", "text/javascript; charset=utf-8"),
}
COLLECTION_PAGES = (set(STATIC) - {"/app.js"}) | {"/favicon.ico"}
CONTENT_SECURITY_POLICY = ("default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self'; "
                           "worker-src 'self'; connect-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
                           "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
REVIEW_DETAILS = ("sample_id", "signer_id", "label", "media_type", "view", "take", "signing_hand", "variant_id",
                  "requires_motion", "mirrored", "notes", "review_status", "reviewer_id", "review_notes", "collection_stage",
                  "start_seconds", "end_seconds") + ANNOTATION_FIELDS + tuple(field for field in FACE_FIELDS if field != "face_tracking_path")


class DemoServer(ThreadingHTTPServer):
    def __init__(self, host, port, checkpoint, device, recording_dir, collection_dir, public_origin=None, admin_hash=None,
                 local_review=False):
        self.public_origin = public_origin
        self.admin_hash = admin_hash
        self.collection = AlphabetCollection(collection_dir)
        self.phone_access = PhoneAccess(collection_dir / ".phone-access.json", self.collection)
        review_access_file = ".local-review-access.json" if local_review else ".review-access.json"
        self.reviewer_access = PhoneAccess(collection_dir / review_access_file, self.collection, role="reviewer")
        if not public_origin:
            from run import device_for, load_model

            self.device = device_for(device)
            self.model, self.labels = load_model(checkpoint, self.device)
            self.recordings = RecordingStore(recording_dir, self.labels)
            self.predict_lock = threading.Lock()
        self.assets = {path: ((ROOT / "webcam" / name).read_bytes(), mime)
                       for path, (name, mime) in STATIC.items()}
        super().__init__((host, port), DemoHandler)
        port = self.server_port
        self.hosts = ({urlsplit(public_origin).netloc} if public_origin else {f"127.0.0.1:{port}", f"localhost:{port}"})
        self.review_origin = public_origin or (f"http://localhost:{port}" if local_review else None)

    def predict(self, frame):
        import torch
        from run import image_tensor

        with torch.inference_mode(), self.predict_lock:
            tensor = image_tensor(frame).unsqueeze(0)
            return self.model(tensor.to(self.device)).softmax(dim=1)[0].cpu().tolist()

    def session_origin(self, host):
        if self.public_origin:
            return self.public_origin
        if self.review_origin == f"http://{host}":
            return self.review_origin
        return None

    def identity(self, token, *, protected):
        if not protected:
            return {"role": "coordinator"}
        if isinstance(token, str) and TOKEN.fullmatch(token):
            if self.public_origin and secrets.compare_digest(self.phone_access.digest(token), self.admin_hash):
                return {"role": "coordinator"}
            reviewer = self.reviewer_access.principal(token)
            if reviewer:
                return {"role": "reviewer", "batch": reviewer[0], "reviewer_id": reviewer[1], "batches": reviewer[2]}
            if self.public_origin:
                signer = self.phone_access.principal(token)
                if signer:
                    return {"role": "signer", "batch": signer[0], "signer_id": signer[1], "batches": signer[2]}
        return {"role": "locked"}

    @staticmethod
    def scoped_state(state, identity):
        if identity["role"] == "reviewer":
            config = state["config"]
            return {**{key: state.get(key) for key in ("batch", "phase", "revision")},
                    "config": {"reference": config["reference"], "video_plan": config["video_plan"],
                               "dataset_type": dataset_type(config), "signer_ids": signer_ids(config)} if config else None,
                    "full_targets": state["full_targets"], "signer_phases": state.get("signer_phases", {}),
                    "pilot_progress": state.get("pilot_progress", {})}
        if not state["config"]:
            return state
        summary = {}
        for signer, signs in state["grid"].items():
            tasks = [task for sign_tasks in signs.values() for task in sign_tasks]
            summary[signer] = {
                "collected": sum(min(task["collected"], task["required"]) for task in tasks),
                "required": sum(task["required"] for task in tasks),
                "approved": sum(min(task["approved"], task["required"]) for task in tasks),
            }
        state["team_progress"] = summary
        if identity["role"] == "signer":
            signer = identity["signer_id"]
            state["grid"] = {signer: state["grid"].get(signer, {})}
            state["phase"] = state.get("signer_phases", {}).get(signer, state["phase"])
            state["pilot_progress"] = {signer: state["pilot_progress"][signer]} if signer in state.get("pilot_progress", {}) else {}
            config = state["config"]
            state["config"] = {"reference": config["reference"], "video_plan": config["video_plan"], "dataset_type": dataset_type(config)}
        return state


class DemoHandler(BaseHTTPRequestHandler):
    timeout = 90  # Allow short clips to upload over a slow phone connection.

    def log_request(self, code="-", size="-"):
        pass  # No per-frame request logs.

    def reply(self, body, mime, status=200, *, download=None, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.send_header("Permissions-Policy", "camera=(self), microphone=()")
        self.send_header("Content-Security-Policy", CONTENT_SECURITY_POLICY)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def json_reply(self, value, status=200, **options):
        self.reply(json.dumps(value).encode(), "application/json", status, **options)

    def identity(self):
        token = PhoneAccess.token_from_cookie(self.headers.get("Cookie"))
        return self.server.identity(token, protected=bool(self.session_origin()))

    def session_origin(self):
        return self.server.session_origin(self.headers.get("Host"))

    def do_GET(self):
        target = urlsplit(self.path)
        if target.path == "/healthz":
            self.json_reply({"status": "ok"})
        elif self.headers.get("Host") not in self.server.hosts:
            self.json_reply({"error": "Open the demo at its local address."}, 403)
        elif target.path.startswith("/api/phone/"):
            self.phone_request(target, write=False)
        elif target.path.startswith("/api/collection/"):
            self.collection_request(target, write=False)
        elif target.path.startswith(ASSET_PREFIX):
            name = target.path.removeprefix(ASSET_PREFIX)
            asset = ASSET_DIR / name
            if name in LANDMARK_ASSETS and asset.is_file():
                self.reply(asset.read_bytes(), LANDMARK_ASSETS[name])
            else:
                self.json_reply({"error": "Landmark asset not available."}, 404)
        elif self.session_origin() and target.path not in COLLECTION_PAGES:
            self.json_reply({"error": "Page not found."}, 404)
        elif self.session_origin() and target.path == "/":
            self.reply(*self.server.assets["/collect"])
        elif target.path == "/api/status":
            self.json_reply({"labels": self.server.labels, "device": str(self.server.device),
                             "max_recording_seconds": MAX_SECONDS})
        elif target.path == "/favicon.ico":
            self.reply(b"", "image/x-icon", 204)
        elif target.path in self.server.assets:
            self.reply(*self.server.assets[target.path])
        else:
            self.json_reply({"error": "Page not found."}, 404)

    def do_POST(self):
        host = self.headers.get("Host")
        origin = self.session_origin() or f"http://{host}"
        if host not in self.server.hosts or self.headers.get("Origin") != origin:
            self.json_reply({"error": "Only the local webcam page can send frames."}, 403)
            return
        target = urlsplit(self.path)
        if target.path.startswith("/api/phone/"):
            self.phone_request(target, write=True)
        elif target.path.startswith("/api/collection/"):
            self.collection_request(target, write=True)
        elif self.session_origin():
            self.json_reply({"error": "Page not found."}, 404)
        elif target.path == "/api/recordings":
            self.save_recording(target.query)
        elif target.path == "/api/predict":
            self.predict_frame()
        else:
            self.json_reply({"error": "Endpoint not found."}, 404)

    def content_length(self):
        try:
            return int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return 0

    def form_json(self, max_bytes=8192):
        length = self.content_length()
        if not 0 < length <= max_bytes or self.headers.get_content_type() != "application/json":
            raise ValueError("Expected collection form details.")
        data = json.loads(self.rfile.read(length))
        if not isinstance(data, dict):
            raise ValueError("Expected collection form details.")
        return data

    def phone_request(self, target, *, write):
        endpoint = target.path.rsplit("/", 1)[-1]
        identity = self.identity()
        origin = self.session_origin()
        try:
            if endpoint == "me" and not write:
                self.json_reply({**identity, "shared": bool(origin), "review_invites": bool(self.server.review_origin)})
            elif endpoint == "login" and write and origin:
                token = self.form_json().get("token")
                identity = self.server.identity(token, protected=True)
                if identity["role"] == "locked":
                    self.json_reply({"error": "This access link is invalid or has been replaced."}, 401)
                else:
                    self.json_reply({**identity, "shared": True}, cookie=PhoneAccess.cookie(token))
            elif endpoint == "logout" and write and origin:
                self.json_reply({"role": "locked", "shared": True}, cookie=PhoneAccess.cookie(""))
            elif endpoint == "invites" and self.server.public_origin and identity["role"] == "coordinator":
                self.invite_request(target, write, self.server.phone_access, self.server.public_origin, "signer_id")
            elif endpoint == "reviewer-invites" and self.server.review_origin and identity["role"] == "coordinator":
                self.invite_request(target, write, self.server.reviewer_access, self.server.review_origin, "reviewer_id")
            else:
                self.json_reply({"error": "Coordinator access required."}, 403)
        except ValueError as error:
            self.json_reply({"error": str(error)}, 400)
        except OSError as error:
            self.log_error("Phone access request failed: %s", error)
            self.json_reply({"error": "Could not read the access settings on the server."}, 500)

    def invite_request(self, target, write, registry, origin, id_field):
        if not write:
            batch = parse_qs(target.query, max_num_fields=1).get("batch", ["batch01"])[0]
            self.server.collection.batch(batch)
            self.json_reply({"active": registry.assigned(batch)})
            return
        form = self.form_json()
        batch, participant, action = (form.get(key) for key in ("batch", id_field, "action"))
        if action not in ("generate", "revoke"):
            raise ValueError("Choose to generate or revoke the access link.")
        token = registry.invite(batch, participant, revoke=action == "revoke")
        link = origin + "/collect?" + urlencode({"batch": batch}) + "#invite=" + token if token else None
        self.json_reply({"link": link, "active": registry.assigned(batch)})

    def collection_request(self, target, *, write):
        endpoint = target.path.rsplit("/", 1)[-1]
        store = self.server.collection
        identity = self.identity()
        if identity["role"] == "locked":
            self.json_reply({"error": "Open your private access link first."}, 401)
            return
        try:
            params = parse_qs(target.query, keep_blank_values=True, max_num_fields=16)
            if any(len(values) != 1 for values in params.values()):
                raise ValueError("The collection request repeated a field.")
            data = {key: values[0] for key, values in params.items()}
            batch = data.pop("batch", "batch01")
            role = identity["role"]
            if role != "coordinator":
                allowed = {"signer": {"take", "unlock-full"} if write else {"state"},
                           "reviewer": {"review", "face", "confirm-plan", "create-batch"} if write else {"state", "review", "media", "statistics"}}[role]
                if batch not in identity.get("batches", [identity["batch"]]) or endpoint not in allowed:
                    self.json_reply({"error": "This link does not grant access to that action or batch."}, 403)
                    return
            if not write:
                if endpoint == "state":
                    revision = store.revision(batch)
                    available = store.batch_ids() if role == "coordinator" else identity.get("batches", [identity["batch"]])
                    if data.get("since") == revision:
                        self.json_reply({"unchanged": True, "revision": revision, "available_batches": available})
                    else:
                        self.json_reply({**self.server.scoped_state(store.state(batch), identity), "available_batches": available})
                elif endpoint == "review":
                    offset = max(0, int(data.get("offset", "0")))
                    result = store.review_queue(batch, data.get("status", "pending"), data.get("phase", "pilot"), offset)
                    if role == "reviewer":
                        result["items"] = [{key: row[key] for key in REVIEW_DETAILS} for row in result["items"]]
                    self.json_reply(result)
                elif endpoint == "statistics":
                    available = store.batch_ids() if role == "coordinator" else identity.get("batches", [identity["batch"]])
                    scope = data.get("scope", "current")
                    if scope not in {"current", "all"}:
                        raise ValueError("Choose current batch or all assigned batches.")
                    self.json_reply(store.statistics([batch] if scope == "current" else available))
                elif endpoint == "media":
                    self.reply(*store.media(batch, data.get("sample")))
                elif endpoint == "labels.csv":
                    self.reply(store.sheet(batch), "text/csv; charset=utf-8", download="labels.csv")
                else:
                    self.json_reply({"error": "Collection endpoint not found."}, 404)
                return

            length = self.content_length()
            mime = self.headers.get_content_type()
            if endpoint == "take":
                if identity["role"] == "signer" and data.get("signer_id") != identity["signer_id"]:
                    self.json_reply({"error": "This link only saves takes for your assigned signer ID."}, 403)
                    return
                if mime not in COLLECTION_MEDIA or not 0 < length <= (MAX_PHOTO if mime == "image/jpeg" else MAX_VIDEO):
                    raise ValueError("Expected a camera photo or a short video within the size limit.")
                payload = self.rfile.read(length)
                if len(payload) != length:
                    raise ValueError("The capture did not finish uploading. Try saving again.")
                result = store.save(batch, data, mime, payload)
                result["state"] = self.server.scoped_state(result["state"], identity)
                self.json_reply(result, 201)
                return
            actions = {"setup": store.setup, "review": store.review, "sign-off": store.sign_off,
                       "confirm-plan": store.confirm_plan, "add-signers": store.add_signers,
                       "unlock-full": store.unlock_signer, "create-batch": store.create_from, "face": store.annotate_face}
            if endpoint not in actions:
                self.json_reply({"error": "Collection endpoint not found."}, 404)
                return
            form = self.form_json({"create-batch": 65536, "face": 3 * 1024 * 1024}.get(endpoint, 8192))
            if role == "signer":
                form["signer_id"] = identity["signer_id"]
            if endpoint == "create-batch":
                if role == "reviewer":
                    form["reviewer_id"] = identity["reviewer_id"]
                with store.lock:
                    result = store.create_from(batch, form)
                    destination = result["batch"]
                    self.server.phone_access.copy_assignments(batch, destination, signer_ids(result["config"]))
                    self.server.reviewer_access.copy_assignments(batch, destination)
                available = store.batch_ids() if role == "coordinator" else [*identity["batches"], destination]
                self.json_reply({**self.server.scoped_state(result, identity), "available_batches": available}, 201)
                return
            if role == "reviewer":
                form["reviewer_id"] = identity["reviewer_id"]
                result = store.review(batch, form, pending_only=True) if endpoint == "review" else actions[endpoint](batch, form)
            else:
                result = actions[endpoint](batch, form)
            if endpoint == "face":
                self.json_reply({"face": result["face"], "state": self.server.scoped_state(result["state"], identity)})
            else:
                self.json_reply(self.server.scoped_state(result, identity))
        except ValueError as error:
            self.json_reply({"error": str(error)}, 400)
        except (OSError, csv.Error) as error:
            self.log_error("Collection request failed: %s", error)
            self.json_reply({"error": "Could not read or write this batch. Check the collection folder."}, 500)

    def save_recording(self, query):
        length = self.content_length()
        mime = self.headers.get_content_type()
        if not 0 < length <= MAX_BYTES or mime not in SUFFIXES:
            self.json_reply({"error": "Expected a short MP4 or WebM recording."}, 400)
            return
        try:
            fields = parse_qs(query, keep_blank_values=True, max_num_fields=4)
            required = {"label", "signer_id", "session_id", "clip_id"}
            if set(fields) != required or any(len(values) != 1 for values in fields.values()):
                raise ValueError("The clip needs a label, signer ID and session ID.")
            payload = self.rfile.read(length)
            if len(payload) != length:
                raise ValueError("The recording did not fully upload. Try saving again.")
            row = self.server.recordings.save(payload, mime, {key: values[0] for key, values in fields.items()})
        except ValueError as error:
            self.json_reply({"error": str(error)}, 400)
            return
        except (OSError, UnicodeError) as error:
            self.log_error("Recording save failed: %s", error)
            self.json_reply({"error": "Could not save this clip on disk. Check the recording folder and try again."}, 500)
            return
        self.json_reply({"clip": row}, 201)

    def predict_frame(self):
        length = self.content_length()
        if length < 1 or length > MAX_FRAME or self.headers.get_content_type() != "image/jpeg":
            self.json_reply({"error": "Expected a small JPEG camera frame."}, 400)
            return
        try:
            payload = self.rfile.read(length)
            with Image.open(io.BytesIO(payload), formats=["JPEG"]) as image:
                if max(image.size) > 1024:
                    raise ValueError("Frame dimensions exceed the demo limit.")
                frame = image.convert("RGB")
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
            self.json_reply({"error": "The camera frame could not be decoded."}, 400)
            return
        try:
            probs = self.server.predict(frame)
        except RuntimeError as error:
            self.log_error("Model inference failed: %s", error)
            self.json_reply({"error": "Model inference failed. Restart the local demo."}, 500)
            return
        self.json_reply({"probabilities": probs})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkpoint", type=Path, default=CHECKPOINT)
    parser.add_argument("--device", choices=("auto", "mps", "cpu", "cuda"), default="auto")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--recordings", type=Path, default=RECORDINGS, help="directory for saved evaluation clips")
    parser.add_argument("--collection", type=Path, default=COLLECTION, help="directory for alphabet collection batches")
    parser.add_argument("--public-origin", default=os.environ.get("NSL_PUBLIC_ORIGIN"), help="HTTPS origin for the authenticated collection-only web mode")
    parser.add_argument("--local-review", action="store_true", help="enable Chrome reviewer testing at localhost on this Mac")
    parser.add_argument("--bind", default="127.0.0.1", help="internal listen address; keep the local demo on loopback")
    parser.add_argument("--tls-cert", type=Path, help="optional TLS certificate for the listener")
    parser.add_argument("--tls-key", type=Path, help="optional TLS private key for the listener")
    parser.add_argument("--open", action="store_true", help="open the demo in your default browser")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535.")
    if not args.public_origin and not args.checkpoint.is_file():
        parser.error(f"Checkpoint not found: {args.checkpoint}")
    if not args.public_origin and args.bind != "127.0.0.1":
        parser.error("Use authenticated collection-only mode for a non-loopback listener.")
    if bool(args.tls_cert) != bool(args.tls_key):
        parser.error("Provide both a TLS certificate and a TLS key.")
    if args.local_review and (args.public_origin or args.tls_cert):
        parser.error("--local-review is for the local HTTP demo only.")
    admin_hash = None
    if args.public_origin:
        parsed = urlsplit(args.public_origin)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or
                parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            parser.error("--public-origin must be an HTTPS origin with no path or credentials.")
        args.public_origin = args.public_origin.rstrip("/")
        admin_hash = os.environ.get("NSL_ADMIN_TOKEN_SHA256", "")
        if not re.fullmatch(r"[a-f0-9]{64}", admin_hash):
            parser.error("Set NSL_ADMIN_TOKEN_SHA256 to the SHA-256 digest of the coordinator’s random access token.")
    try:
        with DemoServer(args.bind, args.port, args.checkpoint, args.device, args.recordings.resolve(),
                        args.collection.resolve(), args.public_origin, admin_hash, args.local_review) as server:
            if args.tls_cert:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
                context.minimum_version = ssl.TLSVersion.TLSv1_2
                context.load_cert_chain(args.tls_cert, args.tls_key)
                server.socket = context.wrap_socket(server.socket, server_side=True)
            url = f"{args.public_origin}/collect" if args.public_origin else f"http://127.0.0.1:{server.server_port}/"
            print(f"NSL {'shared collection' if args.public_origin else 'webcam demo'}: {url}", flush=True)
            if args.open:
                threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as error:
        parser.exit(1, f"Could not start the webcam demo: {error}\n")


if __name__ == "__main__":
    main()
