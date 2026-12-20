"""A local, resumable capture ledger for the revised NSL alphabet brief."""

import csv
import hashlib
import io
import json
import math
import re
import string
import tempfile
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import cv2
from PIL import Image, ImageOps

from recordings import CLIP_ID, IDENTIFIER, SUFFIXES

VIEWS = ("FRONT", "LEFT45", "RIGHT45", "LEFT90", "RIGHT90", "ELEVATED")
SIGNERS = ("S001", "S002")
LETTERS = string.ascii_uppercase
FULL_PHOTOS_PER_VIEW = 5
FULL_VIDEOS_PER_LETTER = 3
MAX_PHOTO = 12 * 1024 * 1024
MAX_VIDEO = 32 * 1024 * 1024
MAX_SECONDS = 12
MEDIA = {"image/jpeg": ("image", ".jpg"), "video/quicktime": ("video", ".mov"),
         **{mime: ("video", ext) for mime, ext in SUFFIXES.items()}}
FIELDS = ("sample_id", "file_path", "media_type", "label", "signer_id", "session_id", "view", "signing_hand",
          "take", "requires_motion", "mirrored", "start_seconds", "end_seconds", "variant_id", "review_status",
          "reviewer_id", "consent_ref", "notes", "collection_stage", "signer_confirmed", "review_notes",
          "width", "height", "fps", "sha256", "captured_at_utc")
STATUSES = ("pending", "approved", "rejected", "needs_review")


def valid_id(value, title):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f"{title} needs 1–32 letters, numbers, dashes or underscores and must start with a letter or number.")
    return value


def note(value, title, size=400):
    if not isinstance(value, str) or len(value) > size or any(ord(char) < 32 for char in value):
        raise ValueError(f"{title} must be a single line of up to {size} characters.")
    value = value.strip()
    return "'" + value if value.startswith(("=", "+", "-", "@")) else value


def letters(value):
    if not isinstance(value, str):
        raise ValueError("Enter A–Z letters separated by spaces or commas.")
    cleaned = re.sub(r"[ ,]+", "", value.strip().upper())
    if any(letter not in LETTERS for letter in cleaned):
        raise ValueError("Enter A–Z letters separated by spaces or commas.")
    return "".join(sorted(set(cleaned)))


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def signer_ids(config):
    return config.get("signer_ids", list(SIGNERS))


def parse_roster(value):
    if not isinstance(value, str):
        raise ValueError("Enter coded signer IDs separated by commas or spaces.")
    roster = [valid_id(item, "Signer ID") for item in re.split(r"[,\s]+", value.strip()) if item]
    if len(roster) != len(set(roster)):
        raise ValueError("Use distinct signer IDs in this batch.")
    return roster


class AlphabetCollection:
    def __init__(self, root):
        self.root = root
        self.lock = threading.RLock()

    def batch(self, batch):
        return self.root / valid_id(batch, "Batch ID")

    def config(self, batch):
        path = self.batch(batch) / "protocol.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def rows(self, batch):
        path = self.batch(batch) / "labels.csv"
        if not path.is_file():
            return []
        with path.open(newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file)
            if tuple(reader.fieldnames or ()) != FIELDS:
                raise ValueError("This batch's labels.csv layout has changed. Restore its original columns first.")
            return list(reader)

    @staticmethod
    def confirmed_plan(data):
        pilot = letters(data.get("pilot_letters"))
        motion = letters(data.get("motion_letters"))
        reference = note(data.get("reference"), "Agreed NSL reference", 160)
        if not 2 <= len(pilot) <= 6 or not set(pilot).intersection(motion):
            raise ValueError("Choose 2–6 pilot letters, including at least one reviewer-identified movement letter.")
        if not reference or data.get("motion_confirmed") is not True:
            raise ValueError("Record the agreed NSL reference and confirm a fluent NSL reviewer checked the motion list.")
        return {"reference": reference, "pilot_letters": pilot, "motion_letters": motion,
                "motion_reviewer_id": valid_id(data.get("reviewer_id"), "NSL reviewer ID"),
                "motion_confirmed_at": stamp()}

    def write_config(self, batch, config):
        path = self.batch(batch)
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=path) as temp:
            draft = Path(temp) / "protocol.json"
            draft.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
            draft.replace(path / "protocol.json")

    def setup(self, batch, data):
        mode = data.get("video_plan")
        if mode not in ("all", "motion"):
            raise ValueError("Choose a video collection plan.")
        roster = parse_roster(data.get("signer_ids", ", ".join(SIGNERS)))
        if not 2 <= len(roster) <= 20:
            raise ValueError("Use 2–20 distinct signer IDs in this batch.")
        config = {"video_plan": mode, "signer_ids": roster}
        if data.get("defer_review") is True:
            config.update(reference="", pilot_letters="", motion_letters="", plan_pending=True)
        else:
            config.update(self.confirmed_plan(data))
        with self.lock:
            path = self.batch(batch)
            if self.config(batch) or (path / "labels.csv").exists():
                raise ValueError("This batch already has a collection plan. Choose another batch ID for a different plan.")
            self.write_config(batch, config)
        return self.state(batch)

    def confirm_plan(self, batch, data):
        plan = self.confirmed_plan(data)
        with self.lock:
            config = self.config(batch)
            if not config or not config.get("plan_pending"):
                raise ValueError("This collection plan has already been confirmed.")
            config.update(plan)
            config.pop("plan_pending")
            self.write_config(batch, config)
        return self.state(batch)

    def add_signers(self, batch, data):
        additional = parse_roster(data.get("signer_ids"))
        if not additional:
            raise ValueError("Enter at least one new signer code.")
        with self.lock:
            config = self.config(batch)
            if not config or config.get("full_unlocked_at"):
                raise ValueError("Add signers before the full collection is unlocked.")
            roster = list(dict.fromkeys([*signer_ids(config), *additional]))
            if len(roster) > 20:
                raise ValueError("Use up to 20 signer IDs in this batch.")
            config["signer_ids"] = roster
            self.write_config(batch, config)
        return self.state(batch)

    @staticmethod
    def tasks(config, phase, label):
        rows = [("image", view, 1 if phase == "pilot" else FULL_PHOTOS_PER_VIEW) for view in VIEWS]
        if phase == "pilot" or config["video_plan"] == "all" or label in config["motion_letters"]:
            rows.append(("video", "FRONT", 1 if phase == "pilot" else FULL_VIDEOS_PER_LETTER))
        return rows

    @staticmethod
    def full_targets(config):
        config = config or {"video_plan": "all"}
        video_letters = len(LETTERS) if config["video_plan"] == "all" else len(config["motion_letters"])
        return {
            "letters": len(LETTERS),
            "photo_views": len(VIEWS),
            "photos_per_view": FULL_PHOTOS_PER_VIEW,
            "videos_per_letter": FULL_VIDEOS_PER_LETTER,
            "video_letters": video_letters,
        }

    @staticmethod
    def counts(rows, phase):
        collected, approved = Counter(), Counter()
        for row in rows:
            if row["collection_stage"] != phase:
                continue
            key = (row["signer_id"], row["label"], row["media_type"], row["view"])
            if row["review_status"] == "approved":
                approved[key] += 1
            if row["review_status"] == "approved" or (row["review_status"] == "pending" and row["signer_confirmed"] == "true"):
                collected[key] += 1
        return collected, approved

    def grid(self, config, rows, phase):
        collected, approved = self.counts(rows, phase)
        alphabet = config["pilot_letters"] if phase == "pilot" else LETTERS
        return {signer: {label: [
            {"media_type": media, "view": view, "required": target,
             "collected": collected[(signer, label, media, view)], "approved": approved[(signer, label, media, view)]}
            for media, view, target in self.tasks(config, phase, label)
        ] for label in alphabet} for signer in signer_ids(config)}

    def revision(self, batch):
        with self.lock:
            path = self.batch(batch)
            parts = []
            for name in ("protocol.json", "labels.csv"):
                try:
                    info = (path / name).stat()
                    parts.append(f"{info.st_ino}-{info.st_mtime_ns}-{info.st_size}")
                except FileNotFoundError:
                    parts.append("0")
            return ":".join(parts)

    def state(self, batch):
        with self.lock:
            config = self.config(batch)
            revision = self.revision(batch)
            targets = self.full_targets(config)
            if not config:
                return {"batch": batch, "config": None, "max_seconds": MAX_SECONDS,
                        "revision": revision, "full_targets": targets}
            if config.get("plan_pending"):
                return {"batch": batch, "config": config, "phase": "planning", "max_seconds": MAX_SECONDS,
                        "revision": revision, "full_targets": targets,
                        "grid": {signer: {} for signer in signer_ids(config)}, "total_saved": 0, "flags": 0}
            rows = self.rows(batch)
            phase = "full" if config.get("full_unlocked_at") else "pilot"
            return {"batch": batch, "config": config, "phase": phase, "max_seconds": MAX_SECONDS, "revision": revision,
                    "full_targets": targets,
                    "grid": self.grid(config, rows, phase), "total_saved": len(rows),
                    "flags": sum(row["review_status"] in {"needs_review", "rejected"} for row in rows)}

    def sign_off(self, batch, data):
        with self.lock:
            config = self.config(batch)
            if not config or config.get("plan_pending") or config.get("full_unlocked_at"):
                raise ValueError("There is no pilot awaiting sign-off.")
            reviewer = valid_id(data.get("reviewer_id"), "NSL reviewer ID")
            lead = valid_id(data.get("ml_lead"), "ML lead ID")
            if data.get("confirmed") is not True:
                raise ValueError("Confirm the two pilot checks before unlocking the full collection.")
            grid = self.grid(config, self.rows(batch), "pilot")
            missing = {signer: sum(max(0, task["required"] - task["approved"])
                                  for tasks in signs.values() for task in tasks)
                       for signer, signs in grid.items()}
            waiting = [f"{signer}: {count} remaining" for signer, count in missing.items() if count]
            if waiting:
                raise ValueError("Pilot views and videos for every assigned signer need reviewer approval before the full stage opens. "
                                 + ", ".join(waiting) + ".")
            config.update(pilot_signoff_reviewer=reviewer, pilot_signoff_ml_lead=lead, full_unlocked_at=stamp())
            dest = self.batch(batch) / "protocol.json"
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                draft = Path(tmp) / dest.name
                draft.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
                draft.replace(dest)
        return self.state(batch)

    @staticmethod
    def write_sheet(path, rows):
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)

    def review(self, batch, data, *, pending_only=False):
        sample = data.get("sample_id")
        status = data.get("review_status")
        reviewer = valid_id(data.get("reviewer_id"), "NSL reviewer ID")
        notes = note(data.get("review_notes", ""), "Review notes")
        if status not in STATUSES[1:] or (status != "approved" and not notes):
            raise ValueError("Choose a review decision. Explain rejected or flagged samples.")
        with self.lock:
            path = self.batch(batch)
            rows = self.rows(batch)
            row = next((row for row in rows if row["sample_id"] == sample), None)
            if not row:
                raise ValueError("The sample is not in this batch.")
            if self.config(batch).get("full_unlocked_at") and row["collection_stage"] == "pilot":
                raise ValueError("Pilot decisions are locked after sign-off.")
            if pending_only and row["review_status"] not in ("pending", "needs_review"):
                if (row["review_status"], row["reviewer_id"], row["review_notes"]) == (status, reviewer, notes):
                    return self.state(batch)
                raise ValueError("This take already has a decision. Refresh the review queue.")
            row.update(review_status=status, reviewer_id=reviewer, review_notes=notes)
            with tempfile.TemporaryDirectory(dir=path) as tmp:
                draft = Path(tmp) / "labels.csv"
                self.write_sheet(draft, rows)
                draft.replace(path / "labels.csv")
        return self.state(batch)

    def save(self, batch, data, mime, payload):
        signer = data.get("signer_id")
        label = data.get("label")
        session = valid_id(data.get("session_id"), "Session ID")
        consent = valid_id(data.get("consent_ref"), "Permission record reference")
        variant = valid_id(data["variant_id"], "Variant ID") if data.get("variant_id") else ""
        hand, sample = data.get("signing_hand"), data.get("sample_id")
        media, suffix = MEDIA[mime]
        confirmed = data.get("confirmed") == "true"
        notes = note(data.get("notes", ""), "Capture notes")
        mirrored = data.get("mirrored") == "true"
        if hand not in {"L", "R", "BOTH"} or not CLIP_ID.fullmatch(sample or ""):
            raise ValueError("Select the signer and signing hand before saving.")
        if not confirmed and not notes:
            raise ValueError("Explain what needs review before saving a flagged take.")
        with self.lock:
            path = self.batch(batch)
            config = self.config(batch)
            if not config:
                raise ValueError("Set up the collection plan first.")
            if config.get("plan_pending"):
                raise ValueError("Wait for a reviewer to confirm the alphabet reference and practice letters before capturing.")
            if signer not in signer_ids(config):
                raise ValueError("This signer is not assigned to the batch.")
            phase = "full" if config.get("full_unlocked_at") else "pilot"
            rows = self.rows(batch)
            old = next((row for row in rows if row["sample_id"] == sample), None)
            if old:
                if (old["signer_id"], old["session_id"], old["label"]) != (signer, session, label):
                    raise ValueError("This capture ID is already in use.")
                return {"take": old, "state": self.state(batch)}
            alphabet = self.grid(config, rows, phase)[signer]
            remaining = next((item for item in alphabet.get(label, []) if item["collected"] < item["required"]), None)
            if phase != data.get("phase") or not remaining or (media, data.get("view")) != (remaining["media_type"], remaining["view"]):
                raise ValueError("The expected angle or step changed. Refresh progress and capture the current step.")
            view = remaining["view"]
            used = [int(row["take"][1:]) for row in rows if (row["signer_id"], row["session_id"], row["label"],
                    row["view"], row["media_type"]) == (signer, session, label, view, media)]
            take = f"T{max(used, default=0)+1:02d}"
            name = Path("media", signer, session, label, f"{signer}_{label}_{view}_{hand}_{take}{suffix}").as_posix()
            dest = path / name
            if dest.exists():
                raise ValueError("The destination already exists. Check the batch folder before saving.")
            with tempfile.TemporaryDirectory(prefix=".capture-", dir=path) as tmp:
                stage = Path(tmp) / dest.name
                stage.write_bytes(payload)
                width, height, fps, checksum = self.inspect_media(stage, media, payload)
                if any(row["sha256"] == checksum for row in rows):
                    raise ValueError("This exact capture is already in the sheet. Re-perform the sign for a new take.")
                row = {field: "" for field in FIELDS}
                row.update(sample_id=sample, file_path=name, media_type=media, label=label, signer_id=signer,
                           session_id=session, view=view, signing_hand=hand, take=take,
                           requires_motion=str(label in config["motion_letters"]).lower(), mirrored=str(mirrored).lower(),
                           variant_id=variant, review_status="pending" if confirmed else "needs_review", consent_ref=consent,
                           notes=notes, collection_stage=phase, signer_confirmed=str(confirmed).lower(), width=width,
                           height=height, fps=fps, sha256=checksum, captured_at_utc=stamp())
                sheet = Path(tmp) / "labels.csv"
                self.write_sheet(sheet, [*rows, row])
                dest.parent.mkdir(parents=True, exist_ok=True)
                stage.rename(dest)
                try:
                    sheet.replace(path / "labels.csv")
                except OSError:
                    dest.unlink(missing_ok=True)
                    raise
        return {"take": row, "state": self.state(batch)}

    @staticmethod
    def inspect_media(path, media, payload):
        if media == "image":
            try:
                with Image.open(io.BytesIO(payload), formats=["JPEG"]) as image:
                    if image.width * image.height > 25_000_000:
                        raise ValueError("This photo exceeds the size limit.")
                    pixels = ImageOps.exif_transpose(image).convert("RGB")
                    digest = hashlib.sha256(f"{pixels.size}:".encode() + pixels.tobytes()).hexdigest()
                    return pixels.width, pixels.height, "", digest
            except (OSError, Image.DecompressionBombError) as error:
                raise ValueError("That photo could not be opened.") from error
        cap = cv2.VideoCapture(str(path))
        try:
            width, height = (int(cap.get(key)) for key in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT))
            fps, frames = (cap.get(key) for key in (cv2.CAP_PROP_FPS, cv2.CAP_PROP_FRAME_COUNT))
            if not cap.isOpened() or min(width, height) < 1 or width * height > 25_000_000 or not math.isfinite(fps) or fps <= 0 or not cap.grab():
                raise ValueError("That clip could not be read. Try another take in Chrome.")
            if math.isfinite(frames) and frames > 0 and frames / fps > MAX_SECONDS + 3:
                raise ValueError(f"Keep clips under {MAX_SECONDS} seconds.")
            return width, height, round(fps, 3), hashlib.sha256(payload).hexdigest()
        finally:
            cap.release()

    def sheet(self, batch):
        with self.lock:
            buffer = io.StringIO(newline="")
            writer = csv.DictWriter(buffer, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(self.rows(batch))
            return buffer.getvalue().encode("utf-8")

    def review_queue(self, batch, status, phase, offset):
        with self.lock:
            rows = [row for row in reversed(self.rows(batch)) if row["review_status"] == status
                    and row["collection_stage"] == phase]
            return {"items": rows[offset:offset+25], "total": len(rows)}

    def media(self, batch, sample):
        with self.lock:
            row = next((row for row in self.rows(batch) if row["sample_id"] == sample), None)
            if not row:
                raise ValueError("This sample does not exist in this batch.")
            root = self.batch(batch).resolve()
            path = (root / row["file_path"]).resolve()
            if not path.is_relative_to(root) or not path.is_file():
                raise ValueError("This sample's file is missing.")
            mime = next(mime for mime, (_, ext) in MEDIA.items() if ext == path.suffix)
            return path.read_bytes(), mime
