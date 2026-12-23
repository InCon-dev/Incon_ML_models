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
SENTENCE_SECONDS = 30
DATASET_TYPES = ("alphabet", "words", "sentences", "gestures")
MEDIA = {"image/jpeg": ("image", ".jpg"), "video/quicktime": ("video", ".mov"),
         **{mime: ("video", ext) for mime, ext in SUFFIXES.items()}}
LEGACY_FIELDS = ("sample_id", "file_path", "media_type", "label", "signer_id", "session_id", "view", "signing_hand",
          "take", "requires_motion", "mirrored", "start_seconds", "end_seconds", "variant_id", "review_status",
          "reviewer_id", "consent_ref", "notes", "collection_stage", "signer_confirmed", "review_notes",
          "width", "height", "fps", "sha256", "captured_at_utc")
ANNOTATION_FIELDS = ("dataset_type", "task_title", "task_prompt", "duration_seconds", "annotation_label", "translation",
                     "translation_language")
PREVIOUS_FIELDS = LEGACY_FIELDS + ANNOTATION_FIELDS
FACE_FIELDS = ("face_status", "face_caption", "face_events", "face_reviewer_id", "face_reviewed_at_utc",
               "face_tracking_path", "face_tracking_frames", "face_detected_frames")
FIELDS = PREVIOUS_FIELDS + FACE_FIELDS
STATUSES = ("pending", "approved", "rejected", "needs_review")
FACE_STATUSES = ("unreviewed", "present", "none", "uncertain")
FACE_REGIONS = ("brows", "eyes", "mouth", "cheeks_nose", "head", "whole_face")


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


def dataset_type(config):
    return (config or {}).get("dataset_type", "alphabet")


def parse_tasks(items, stage):
    if not isinstance(items, list) or not items:
        raise ValueError(f"Add at least one {stage} task.")
    tasks = {}
    for index, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Check task {index} in the {stage} round.")
        title = note(item.get("title", ""), "Task name", 100)
        prompt = note(item.get("prompt", ""), "Recording instructions", 400)
        counts = {key: item.get(key, 0) for key in ("photos", "videos")}
        if not title or any(type(count) is not int or count < 0 or count > 999 for count in counts.values()) or not any(counts.values()):
            raise ValueError(f"Enter a name and a valid photo or video target for {stage} task {index}.")
        tasks[f"{'P' if stage == 'practice' else 'M'}{index:03d}"] = {"title": title, "prompt": prompt, **counts}
    return tasks


def annotation_for(row, data, status):
    label = note(data.get("annotation_label", row["annotation_label"]), "Annotation label", 160)
    translation = note(data.get("translation", row["translation"]), "Translation", 1200)
    language = data.get("translation_language", row["translation_language"]) if translation else ""
    if (status == "approved" and not label) or (status == "approved" and row["dataset_type"] == "sentences" and not translation):
        raise ValueError("Enter the annotation label and, for sentences, a translation before approving.")
    if translation:
        language = valid_id(language, "Translation language code")
    result = {"annotation_label": label, "translation": translation, "translation_language": language}
    if row["media_type"] != "video":
        return result
    start = data.get("start_seconds", row["start_seconds"])
    end = data.get("end_seconds", row["end_seconds"])
    if status == "approved" or start != "" or end != "":
        try:
            start, end = round(float(start), 3), round(float(end), 3)
            duration = float(row["duration_seconds"])
        except (ValueError, TypeError) as error:
            raise ValueError("Enter both start and end times in seconds.") from error
        if not 0 <= start < end <= duration:
            raise ValueError(f"Use a start before the end, within the {duration:g}-second clip.")
        result.update(start_seconds=f"{start:g}", end_seconds=f"{end:g}")
    return result


def finite_number(value, minimum, maximum, title):
    if type(value) not in (int, float) or not minimum <= value <= maximum or not math.isfinite(value):
        raise ValueError(f"Invalid {title}.")
    return round(value, 4)


def facial_events(data, duration):
    status = data.get("face_status", "unreviewed")
    events = data.get("face_events", [])
    if status not in FACE_STATUSES or not isinstance(events, list) or len(events) > 30:
        raise ValueError("Choose a facial review status and enter up to 30 expressions.")
    if (status == "present" and not events) or (status in ("unreviewed", "none") and events):
        raise ValueError("Describe at least one visible facial gesture, or select an appropriate status without events.")
    cleaned = []
    for event in events:
        if not isinstance(event, dict) or event.get("region") not in FACE_REGIONS:
            raise ValueError("Choose the corresponding facial region for each gesture.")
        gesture = note(event.get("gesture", ""), "Observed facial movement", 180)
        meaning = note(event.get("meaning", ""), "Meaning in context", 400)
        if not gesture:
            raise ValueError("Describe the observed facial movement for each event.")
        item = {"region": event["region"], "gesture": gesture, "meaning": meaning}
        if duration is not None:
            start = finite_number(event.get("start"), 0, duration, "facial gesture start time")
            end = finite_number(event.get("end"), 0, duration, "facial gesture end time")
            if start >= end:
                raise ValueError("A facial gesture must end after it starts.")
            item.update(start=start, end=end)
        cleaned.append(item)
    return status, cleaned


def face_features(data, duration):
    """Validate time-aligned expression features before storing a separate dataset file."""
    if not isinstance(data, dict) or data.get("version") != "mediapipe-face-v1":
        raise ValueError("Invalid facial tracking format.")
    indices = data.get("landmark_indices")
    names = data.get("blendshape_names")
    frames = data.get("frames")
    if (not isinstance(indices, list) or not 1 <= len(indices) <= 160 or
            any(type(i) is not int or not 0 <= i < 478 for i in indices) or len(set(indices)) != len(indices) or
            not isinstance(names, list) or len(names) != 52 or
            any(not isinstance(n, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,48}", n) for n in names) or len(set(names)) != len(names) or
            not isinstance(frames, list) or not 1 <= len(frames) <= 300 or (duration is None and len(frames) != 1)):
        raise ValueError("Invalid facial feature dimensions.")
    cleaned = []
    previous = -1
    found = 0
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("Invalid facial tracking frame.")
        time = finite_number(frame.get("t"), 0, (duration or 0) + .05, "face frame timestamp")
        if time <= previous or (duration is None and time != 0):
            raise ValueError("Facial tracking timestamps must be ordered within the take.")
        previous = time
        points = frame.get("landmarks")
        if points is None:
            cleaned.append({"t": time, "landmarks": None})
            continue
        scores, matrix = frame.get("blendshapes"), frame.get("head_transform")
        if (not isinstance(points, list) or len(points) != len(indices) * 3 or
                not isinstance(scores, list) or len(scores) != len(names) or
                not isinstance(matrix, list) or len(matrix) != 16):
            raise ValueError("Invalid detected face features.")
        cleaned.append({"t": time, "landmarks": [finite_number(v, -4, 4, "facial landmark") for v in points],
                        "blendshapes": [finite_number(v, 0, 1, "blendshape score") for v in scores],
                        "head_transform": [finite_number(v, -10000, 10000, "head transform") for v in matrix]})
        found += 1
    return {"version": data["version"], "landmark_indices": indices, "blendshape_names": names, "frames": cleaned}, found


def signer_phase(config, signer):
    if config.get("plan_pending"):
        return "planning"
    return "full" if config.get("full_unlocked_at") or signer in config.get("signer_unlocks", {}) else "pilot"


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

    def batch_ids(self):
        return sorted(path.name for path in self.root.iterdir() if (path / "protocol.json").is_file()) if self.root.is_dir() else []

    def rows(self, batch):
        path = self.batch(batch) / "labels.csv"
        if not path.is_file():
            return []
        with path.open(newline="", encoding="utf-8-sig") as file:
            reader = csv.DictReader(file)
            if tuple(reader.fieldnames or ()) not in (LEGACY_FIELDS, PREVIOUS_FIELDS, FIELDS):
                raise ValueError("This batch's labels.csv layout has changed. Restore its original columns first.")
            return [{**dict.fromkeys(ANNOTATION_FIELDS + FACE_FIELDS, ""), **row} for row in reader]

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

    def create_from(self, source, data):
        destination = valid_id(data.get("batch_id"), "New batch ID")
        with self.lock:
            parent = self.config(source)
            if not parent:
                raise ValueError("Open an existing batch first.")
            roster = parse_roster(data.get("signer_ids", ", ".join(signer_ids(parent))))
            if not roster or any(signer not in signer_ids(parent) for signer in roster):
                raise ValueError("Choose one or more signers assigned to the source batch.")
            if self.config(destination) or (self.batch(destination) / "labels.csv").exists():
                raise ValueError("A batch with this ID already exists. Choose another ID.")
            kind = data.get("dataset_type", "alphabet")
            if kind not in DATASET_TYPES:
                raise ValueError("Choose a dataset type.")
            config = {"dataset_type": kind, "video_plan": parent["video_plan"], "signer_ids": roster, "parent_batch": source,
                      "created_by": valid_id(data.get("reviewer_id", "coordinator"), "Creator code"), "created_at": stamp()}
            if kind != "alphabet":
                config.update(reference="", task_plan={"pilot": parse_tasks(data.get("practice_tasks"), "practice"),
                                                       "full": parse_tasks(data.get("main_tasks"), "main")})
            elif data.get("copy_plan") is True and dataset_type(parent) == "alphabet" and not parent.get("plan_pending"):
                for key in ("reference", "pilot_letters", "motion_letters", "motion_reviewer_id", "motion_confirmed_at"):
                    if key in parent:
                        config[key] = parent[key]
            else:
                config.update(reference="", pilot_letters="", motion_letters="", plan_pending=True)
            self.write_config(destination, config)
        return self.state(destination)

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
        if dataset_type(config) != "alphabet":
            return {stage: {"tasks": len(tasks), "photos": sum(task["photos"] for task in tasks.values()),
                            "videos": sum(task["videos"] for task in tasks.values())}
                    for stage, tasks in config["task_plan"].items()}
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
        if dataset_type(config) != "alphabet":
            return {signer: {code: [{"media_type": media, "view": "FRONT", "required": target[media_key],
                                     "collected": collected[(signer, code, media, "FRONT")],
                                     "approved": approved[(signer, code, media, "FRONT")],
                                     "title": target["title"], "prompt": target["prompt"]}
                                    for media, media_key in (("image", "photos"), ("video", "videos")) if target[media_key]]
                             for code, target in config["task_plan"][phase].items()} for signer in signer_ids(config)}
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
                        "grid": {signer: {} for signer in signer_ids(config)}, "total_saved": 0, "flags": 0,
                        "signer_phases": {signer: "planning" for signer in signer_ids(config)}, "pilot_progress": {}}
            rows = self.rows(batch)
            phases = {signer: signer_phase(config, signer) for signer in signer_ids(config)}
            pilot = self.grid(config, rows, "pilot")
            full = self.grid(config, rows, "full") if "full" in phases.values() else {}
            phase = next(iter(phases.values())) if len(set(phases.values())) == 1 else "mixed"
            pilot_progress = {}
            for signer, signs in pilot.items():
                tasks = [task for sign_tasks in signs.values() for task in sign_tasks]
                pilot_progress[signer] = {"collected": sum(min(t["collected"], t["required"]) for t in tasks),
                                          "approved": sum(min(t["approved"], t["required"]) for t in tasks),
                                          "required": sum(t["required"] for t in tasks),
                                          "unlocked": phases[signer] == "full"}
            return {"batch": batch, "config": config, "phase": phase,
                    "max_seconds": SENTENCE_SECONDS if dataset_type(config) == "sentences" else MAX_SECONDS, "revision": revision,
                    "full_targets": targets, "signer_phases": phases, "pilot_progress": pilot_progress,
                    "grid": {signer: (full if stage == "full" else pilot)[signer] for signer, stage in phases.items()}, "total_saved": len(rows),
                    "flags": sum(row["review_status"] in {"needs_review", "rejected"} for row in rows)}

    def unlock_signer(self, batch, data):
        signer = valid_id(data.get("signer_id"), "Signer ID")
        with self.lock:
            config = self.config(batch)
            if not config or config.get("plan_pending") or signer not in signer_ids(config):
                raise ValueError("This signer has no practice round to unlock.")
            if signer_phase(config, signer) == "full":
                return self.state(batch)
            progress = self.state(batch)["pilot_progress"][signer]
            remaining = progress["required"] - progress["approved"]
            if remaining:
                raise ValueError(f"{signer} still needs {remaining} approved practice takes.")
            config.setdefault("signer_unlocks", {})[signer] = stamp()
            self.write_config(batch, config)
        return self.state(batch)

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
    def write_sheet(path, rows, fields=FIELDS):
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=fields, extrasaction="ignore")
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
            config = self.config(batch)
            typed = dataset_type(config) != "alphabet"
            update = {"review_status": status, "reviewer_id": reviewer, "review_notes": notes}
            if typed:
                update.update(annotation_for(row, data, status))
            if all(row[field] == value for field, value in update.items()):
                return self.state(batch)
            if signer_phase(config, row["signer_id"]) == "full" and row["collection_stage"] == "pilot":
                raise ValueError("Pilot decisions are locked after sign-off.")
            if pending_only and row["review_status"] not in ("pending", "needs_review"):
                raise ValueError("This take already has a decision. Refresh the review queue.")
            row.update(update)
            with tempfile.TemporaryDirectory(dir=path) as tmp:
                draft = Path(tmp) / "labels.csv"
                self.write_sheet(draft, rows)
                draft.replace(path / "labels.csv")
        return self.state(batch)

    def annotate_face(self, batch, data):
        reviewer = valid_id(data.get("reviewer_id"), "NSL reviewer ID")
        with self.lock:
            path = self.batch(batch)
            rows = self.rows(batch)
            row = next((row for row in rows if row["sample_id"] == data.get("sample_id")), None)
            if not row:
                raise ValueError("The sample is not in this batch.")
            duration = None
            if row["media_type"] == "video":
                if row["duration_seconds"]:
                    duration = float(row["duration_seconds"])
                else:
                    payload, mime = self.media(batch, row["sample_id"])
                    with tempfile.TemporaryDirectory() as temp:
                        clip = Path(temp) / ("clip" + MEDIA[mime][1])
                        clip.write_bytes(payload)
                        *_, duration = self.inspect_media(clip, "video", payload, SENTENCE_SECONDS, True)
                    row["duration_seconds"] = duration
            status, events = facial_events(data, duration)
            caption = " | ".join(event["gesture"] + (f" ({event['meaning']})" if event["meaning"] else "") for event in events)
            row.update(face_status=status, face_caption=caption, face_events=json.dumps(events, ensure_ascii=False),
                       face_reviewer_id=reviewer, face_reviewed_at_utc=stamp())
            features = data.get("tracking")
            created = None
            with tempfile.TemporaryDirectory(dir=path) as tmp:
                scratch = Path(tmp)
                if features is not None:
                    tracking, found = face_features(features, duration)
                    tracking.update(sample_id=row["sample_id"], media_sha256=row["sha256"], media_type=row["media_type"],
                                    model="mediapipe_face_landmarker_float16_1", coordinate_space="normalized_image_xyz",
                                    source_width=int(row["width"]), source_height=int(row["height"]),
                                    sample_rate_hz=8 if duration is not None else None)
                    content = json.dumps(tracking, separators=(",", ":"), ensure_ascii=False).encode()
                    digest = hashlib.sha256(content).hexdigest()[:16]
                    media_path = Path(row["file_path"])
                    if media_path.is_absolute() or ".." in media_path.parts or media_path.parts[0] != "media":
                        raise ValueError("Invalid capture path.")
                    name = media_path.with_suffix(f".face-{digest}.json")
                    dest = path / name
                    if not dest.is_file():
                        staged = scratch / "face.json"
                        staged.write_bytes(content)
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        staged.replace(dest)
                        created = dest
                    row.update(face_tracking_path=name.as_posix(), face_tracking_frames=len(tracking["frames"]), face_detected_frames=found)
                draft = scratch / "labels.csv"
                try:
                    self.write_sheet(draft, rows)
                    draft.replace(path / "labels.csv")
                except OSError:
                    if created:
                        created.unlink(missing_ok=True)
                    raise
            return {"face": {field: str(row[field]) for field in FACE_FIELDS if field != "face_tracking_path"}, "state": self.state(batch)}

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
        if not CLIP_ID.fullmatch(sample or ""):
            raise ValueError("Select the signer and signing hand before saving.")
        if not confirmed and not notes:
            raise ValueError("Explain what needs review before saving a flagged take.")
        with self.lock:
            path = self.batch(batch)
            config = self.config(batch)
            if not config:
                raise ValueError("Set up the collection plan first.")
            kind = dataset_type(config)
            hands = {"L", "R", "BOTH", "NONE"} if kind == "gestures" else {"L", "R", "BOTH"}
            if hand not in hands:
                raise ValueError("Select the signing hand before saving.")
            if config.get("plan_pending"):
                raise ValueError("Wait for a reviewer to confirm the alphabet reference and practice letters before capturing.")
            if signer not in signer_ids(config):
                raise ValueError("This signer is not assigned to the batch.")
            phase = signer_phase(config, signer)
            rows = self.rows(batch)
            old = next((row for row in rows if row["sample_id"] == sample), None)
            if old:
                if (old["signer_id"], old["session_id"], old["label"]) != (signer, session, label):
                    raise ValueError("This capture ID is already in use.")
                return {"take": old, "state": self.state(batch)}
            assignments = self.grid(config, rows, phase)[signer]
            remaining = next((item for item in assignments.get(label, []) if item["collected"] < item["required"]), None)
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
                limit = SENTENCE_SECONDS if kind == "sentences" else MAX_SECONDS
                width, height, fps, checksum, duration = self.inspect_media(stage, media, payload, limit, True)
                if any(row["sha256"] == checksum for row in rows):
                    raise ValueError("This exact capture is already in the sheet. Re-perform the sign for a new take.")
                row = {field: "" for field in FIELDS}
                row.update(sample_id=sample, file_path=name, media_type=media, label=label, signer_id=signer,
                           session_id=session, view=view, signing_hand=hand, take=take,
                           requires_motion=str(label in config.get("motion_letters", "")).lower() if kind == "alphabet" else "",
                           mirrored=str(mirrored).lower(),
                           variant_id=variant, review_status="pending" if confirmed else "needs_review", consent_ref=consent,
                           notes=notes, collection_stage=phase, signer_confirmed=str(confirmed).lower(), duration_seconds=duration, width=width,
                           height=height, fps=fps, sha256=checksum, captured_at_utc=stamp())
                sheet = Path(tmp) / "labels.csv"
                if kind != "alphabet":
                    row.update(dataset_type=kind, task_title=remaining["title"], task_prompt=remaining["prompt"],
                               duration_seconds=duration)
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
    def inspect_media(path, media, payload, limit=MAX_SECONDS, require_duration=False):
        if media == "image":
            try:
                with Image.open(io.BytesIO(payload), formats=["JPEG"]) as image:
                    if image.width * image.height > 25_000_000:
                        raise ValueError("This photo exceeds the size limit.")
                    pixels = ImageOps.exif_transpose(image).convert("RGB")
                    digest = hashlib.sha256(f"{pixels.size}:".encode() + pixels.tobytes()).hexdigest()
                    return pixels.width, pixels.height, "", digest, ""
            except (OSError, Image.DecompressionBombError) as error:
                raise ValueError("That photo could not be opened.") from error
        cap = cv2.VideoCapture(str(path))
        try:
            width, height = (int(cap.get(key)) for key in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT))
            fps, frames = (cap.get(key) for key in (cv2.CAP_PROP_FPS, cv2.CAP_PROP_FRAME_COUNT))
            if not cap.isOpened() or min(width, height) < 1 or width * height > 25_000_000 or not math.isfinite(fps) or fps <= 0 or not cap.grab():
                raise ValueError("That clip could not be read. Try another take in Chrome.")
            duration = frames / fps if math.isfinite(frames) and frames > 0 else None
            if require_duration and (duration is None or duration > limit + 3):
                # Some browser WebM containers omit their duration. Count frames once, with a bound.
                frames = 1
                max_frames = math.ceil((limit + 3) * min(fps, 240))
                while frames <= max_frames and cap.grab():
                    frames += 1
                if frames > max_frames:
                    raise ValueError(f"Keep clips under {limit} seconds.")
                duration = frames / fps
            if duration is not None and duration > limit + 3:
                raise ValueError(f"Keep clips under {limit} seconds.")
            return width, height, round(fps, 3), hashlib.sha256(payload).hexdigest(), round(duration, 3) if duration else ""
        finally:
            cap.release()

    def sheet(self, batch):
        with self.lock:
            buffer = io.StringIO(newline="")
            writer = csv.DictWriter(buffer, fieldnames=FIELDS, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(self.rows(batch))
            return buffer.getvalue().encode("utf-8")

    def review_queue(self, batch, status, phase, offset):
        with self.lock:
            rows = [row for row in reversed(self.rows(batch)) if row["review_status"] == status
                    and (phase == "all" or row["collection_stage"] == phase)]
            return {"items": rows[offset:offset+25], "total": len(rows)}

    def statistics(self, batches):
        """Summarize only the selected, authorized ledgers, without returning sample metadata."""
        with self.lock:
            rows = []
            batch_totals = []
            assigned = set()
            kinds = set()
            labels = {}

            def label_key(kind, label):
                return kind, label.casefold()

            def row_key(row):
                kind = row["dataset_type"] or "alphabet"
                return label_key(kind, row["annotation_label"] or row["task_title"] or row["label"])

            for batch in batches:
                config = self.config(batch)
                if not config:
                    continue
                assigned.update(signer_ids(config))
                kind = dataset_type(config)
                kinds.add(kind)
                samples = self.rows(batch)
                rows.extend(samples)
                if kind == "alphabet":
                    labels.update({label_key(kind, letter): letter for letter in LETTERS})
                else:
                    approved_tasks = {row["label"] for row in samples if row["review_status"] == "approved"}
                    for tasks in config["task_plan"].values():
                        for code, task in tasks.items():
                            if code not in approved_tasks:
                                labels.setdefault(label_key(kind, task["title"]), task["title"])
                batch_totals.append({"batch": batch, "dataset_type": kind, "total": len(samples),
                                     "approved": sum(row["review_status"] == "approved" for row in samples),
                                     "main_approved": sum(row["review_status"] == "approved" and row["collection_stage"] == "full"
                                                          for row in samples)})
            statuses = Counter(row["review_status"] for row in rows)
            media = Counter(row["media_type"] for row in rows)
            approved = [row for row in rows if row["review_status"] == "approved"]
            for row in approved:
                labels[row_key(row)] = row["annotation_label"] or row["task_title"] or row["label"]
            coverage = Counter((row_key(row), row["media_type"]) for row in approved)
            stages = {stage: {"total": sum(row["collection_stage"] == stage for row in rows),
                              "approved": sum(row["collection_stage"] == stage for row in approved)}
                      for stage in ("pilot", "full")}

            # Use only approved main-stage samples with a permission record reference.
            # Identical content is counted once, and conflicting labels are excluded.
            by_digest = {}
            main_candidates = [row for row in approved if row["collection_stage"] == "full" and row["consent_ref"] and row["sha256"]]
            for row in main_candidates:
                by_digest.setdefault(row["sha256"], []).append(row)
            unique = [group[0] for group in by_digest.values()
                      if len({(row_key(row), row["media_type"]) for row in group}) == 1]
            candidates = Counter((row_key(row), row["media_type"]) for row in unique)

            def label_counts(key, label):
                return {"label": label, "approved_photos": coverage[(key, "image")],
                        "approved_videos": coverage[(key, "video")],
                        "candidate_photos": candidates[(key, "image")], "candidate_videos": candidates[(key, "video")]}

            return {"total": len(rows), "assigned_signers": len(assigned), "contributors": len({row["signer_id"] for row in rows}),
                    "statuses": {status: statuses[status] for status in STATUSES},
                    "media": {kind: media[kind] for kind in ("image", "video")}, "stages": stages,
                    "approved_letters": len({row["label"] for row in approved if row["label"] in LETTERS}),
                    "approved_labels": len({row_key(row) for row in approved}),
                    "facial": {"reviewed": sum(row["face_status"] in ("present", "none", "uncertain") for row in approved),
                               "captioned": sum(row["face_status"] == "present" for row in approved),
                               "tracked": sum(int(row["face_detected_frames"] or 0) > 0 for row in approved),
                               "main_candidates": sum(row["face_status"] in ("present", "none") and int(row["face_detected_frames"] or 0) > 0 for row in unique)},
                    "dataset_types": [kind for kind in DATASET_TYPES if kind in kinds],
                    "batches": batch_totals,
                    "training": {"total": len(unique), "photos": sum(row["media_type"] == "image" for row in unique),
                                 "videos": sum(row["media_type"] == "video" for row in unique),
                                 "letters": len({row["label"] for row in unique if row["label"] in LETTERS}),
                                 "labels": len({row_key(row) for row in unique}),
                                 "duplicate_copies": len(main_candidates) - len(by_digest),
                                 "conflicting_groups": len(by_digest) - len(unique)},
                    "labels": [{"dataset_type": key[0], **label_counts(key, labels[key])}
                               for key in sorted(labels, key=lambda key: (DATASET_TYPES.index(key[0]), key[1]))],
                    "letters": [label_counts(label_key("alphabet", letter), letter) for letter in LETTERS]}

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
