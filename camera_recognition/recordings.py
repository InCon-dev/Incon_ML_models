"""Store explicitly saved webcam takes in the held-out video evaluation folder."""

import csv
import math
import re
import tempfile
import threading
from pathlib import Path

import cv2

NO_SIGN = "__no_sign__"

FIELDS = ("file_path", "label", "signer_id", "session_id", "start_seconds", "end_seconds")
SUFFIXES = {"video/webm": ".webm", "video/mp4": ".mp4"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
CLIP_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
MAX_BYTES = 16 * 1024 * 1024
MAX_SECONDS = 12


class RecordingStore:
    def __init__(self, root, labels):
        self.root = root
        self.labels = {*labels, NO_SIGN}
        self.lock = threading.Lock()

    def save(self, payload, mime, meta):
        label = meta.get("label", "")
        signer = meta.get("signer_id", "")
        session = meta.get("session_id", "")
        take = meta.get("clip_id", "")
        if label not in self.labels:
            raise ValueError("Choose a sign label or No sign.")
        if not IDENTIFIER.fullmatch(signer) or not IDENTIFIER.fullmatch(session):
            raise ValueError("Use signer and session IDs with 1–32 letters, numbers, dashes or underscores.")
        if not CLIP_ID.fullmatch(take) or mime not in SUFFIXES or not 0 < len(payload) <= MAX_BYTES:
            raise ValueError("Expected a valid short video recording.")
        name = f"webcam/{take}{SUFFIXES[mime]}"
        row = dict(zip(FIELDS, (name, label, signer, session, "", "")))
        video = self.root / name
        manifest = self.root / "evaluation.csv"

        with self.lock:
            if manifest.exists():
                with manifest.open(newline="", encoding="utf-8-sig") as file:
                    reader = csv.DictReader(file)
                    fields = reader.fieldnames or []
                    if len(fields) != len(set(fields)) or not set(FIELDS[:4]).issubset(fields):
                        raise ValueError("The evaluation CSV is missing required columns. No clip was saved.")
                    rows = list(reader)
                    if any(None in entry for entry in rows):
                        raise ValueError("The evaluation CSV has a malformed row. No clip was saved.")
            else:
                fields, rows = list(FIELDS), []
            prior = next((entry for entry in rows if entry["file_path"] == name), None)
            if prior:
                if video.is_file() and all(prior[key] == row[key] for key in FIELDS[:4]):
                    return row  # Same save retried after a lost response.
                raise ValueError("This take is already in the evaluation CSV.")
            if video.exists():
                raise ValueError("A file already exists for this take.")

            video.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".recording-", dir=self.root) as tmp:
                stage = Path(tmp) / video.name
                stage.write_bytes(payload)
                self._validate_video(stage)
                draft = Path(tmp) / "evaluation.csv"
                with draft.open("w", newline="", encoding="utf-8") as file:
                    writer = csv.DictWriter(file, fieldnames=fields)
                    writer.writeheader()
                    writer.writerows(rows)
                    writer.writerow({key: row.get(key, "") for key in fields})
                stage.rename(video)
                try:
                    draft.replace(manifest)
                except OSError:
                    video.unlink(missing_ok=True)
                    raise
        return row

    @staticmethod
    def _validate_video(path):
        cap = cv2.VideoCapture(str(path))
        try:
            fps = cap.get(cv2.CAP_PROP_FPS)
            frames = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            if not cap.isOpened() or not math.isfinite(fps) or fps <= 0 or not cap.grab():
                raise ValueError("The model could not read this recording. Try again in Chrome.")
            if math.isfinite(frames) and frames > 0 and frames / fps > MAX_SECONDS + 3:
                raise ValueError(f"Keep recordings under {MAX_SECONDS} seconds.")
        finally:
            cap.release()
