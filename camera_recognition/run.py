"""Train the isolated-sign image baseline and evaluate one-sign camera clips."""

import argparse
import csv
import json
import math
import random
from collections import Counter
from pathlib import Path

import cv2
import torch
from PIL import Image, ImageOps
from torch import nn
from torch.utils.data import DataLoader, Dataset
from torchvision import models, transforms

NO_SIGN = "__no_sign__"
UNCERTAIN = "__uncertain__"
FORMAT = "nsl-mobilenet-v3-small-v1"
SIDE = 224
TRANSFORM = transforms.Compose([
    transforms.ToTensor(),
    transforms.Normalize((0.485, 0.456, 0.406), (0.229, 0.224, 0.225)),
])


def image_tensor(image):
    return TRANSFORM(ImageOps.pad(image.convert("RGB"), (SIDE, SIDE), Image.Resampling.BILINEAR))


def device_for(name):
    if name == "auto":
        name = "cuda" if torch.cuda.is_available() else "mps" if torch.backends.mps.is_available() else "cpu"
    return torch.device(name)


def path_under(root, name):
    if not name or Path(name).is_absolute():
        raise ValueError(f"Expected a relative file path: {name!r}")
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f"File missing or outside {root}: {name}")
    return path


def read_csv(path, required):
    with path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError(f"{path} requires columns: {', '.join(sorted(required))}")
        return [{k: (v or "").strip() for k, v in row.items() if isinstance(k, str)} for row in reader]


class SignImages(Dataset):
    def __init__(self, examples):
        self.examples = examples

    def __len__(self):
        return len(self.examples)

    def __getitem__(self, idx):
        path, target = self.examples[idx]
        with Image.open(path) as image:
            return image_tensor(ImageOps.exif_transpose(image)), target


def network(classes, pretrained=False):
    weights = models.MobileNet_V3_Small_Weights.IMAGENET1K_V1 if pretrained else None
    model = models.mobilenet_v3_small(weights=weights)
    model.classifier[-1] = nn.Linear(model.classifier[-1].in_features, len(classes))
    return model


@torch.inference_mode()
def validate(model, loader, device, labels):
    model.eval()
    right, total = Counter(), Counter()
    for images, targets in loader:
        preds = model(images.to(device)).argmax(dim=1).cpu().tolist()
        for target, pred in zip(targets.tolist(), preds):
            total[target] += 1
            right[target] += target == pred
    return {
        "accuracy": sum(right.values()) / sum(total.values()),
        "macro_recall": sum(right[i] / total[i] for i in total) / len(total),
        "per_class": {labels[i]: {"correct": right[i], "count": n} for i, n in sorted(total.items())},
    }


def train(args):
    random.seed(args.seed)
    torch.manual_seed(args.seed)
    manifest = args.data / "images.csv"
    rows = read_csv(manifest, {"file_path", "label", "split", "pixel_sha256"})
    labels = sorted({row["label"] for row in rows})
    if len(labels) < 2 or any(label in {"", NO_SIGN, UNCERTAIN} for label in labels):
        raise ValueError("Invalid training class list.")
    if any(row["split"] not in {"train", "val"} or not row["pixel_sha256"] for row in rows):
        raise ValueError("Image manifest has an invalid split or missing pixel hash.")
    if len({r["pixel_sha256"] for r in rows}) != len(rows):
        raise ValueError("Image manifest contains duplicate pixel hashes. Run the clean step again.")
    ids = {label: idx for idx, label in enumerate(labels)}
    splits = {s: [(path_under(args.data, row["file_path"]), ids[row["label"]])
                  for row in rows if row["split"] == s] for s in ("train", "val")}
    if any({i for _, i in split} != set(ids.values()) for split in splits.values()):
        raise ValueError("Each class must occur in both train and validation.")
    device = device_for(args.device)
    model = network(labels, pretrained=not args.from_scratch).to(device)
    # Avoid a one-image last training batch for the BatchNorm layers.
    train_dl = DataLoader(SignImages(splits["train"]), batch_size=args.batch_size, shuffle=True,
                          drop_last=(len(splits["train"]) % args.batch_size == 1))
    val_dl = DataLoader(SignImages(splits["val"]), batch_size=args.batch_size)
    opt = torch.optim.AdamW(model.parameters(), lr=args.lr)
    objective = nn.CrossEntropyLoss()
    args.output.mkdir(parents=True, exist_ok=False)
    best = -1
    history = []
    print(f"Training on {device}: {len(splits['train'])} train, {len(splits['val'])} validation, {len(labels)} classes", flush=True)
    for epoch in range(1, args.epochs + 1):
        model.train()
        loss_sum = 0.0
        seen = 0
        for images, targets in train_dl:
            images, targets = images.to(device), targets.to(device)
            opt.zero_grad(set_to_none=True)
            loss = objective(model(images), targets)
            loss.backward()
            opt.step()
            loss_sum += float(loss.detach()) * len(images)
            seen += len(images)
        result = validate(model, val_dl, device, labels)
        result.update(epoch=epoch, train_loss=loss_sum / seen)
        history.append(result)
        if result["macro_recall"] > best:
            best = result["macro_recall"]
            state = {k: v.detach().cpu() for k, v in model.state_dict().items()}
            checkpoint = args.output / ".best.tmp"
            torch.save({"format": FORMAT, "state_dict": state, "labels": labels, "epoch": epoch}, checkpoint)
            checkpoint.replace(args.output / "best.pt")
        (args.output / "metrics.json").write_text(json.dumps({
            "validation_scope": "deduplicated images; signer independence unknown",
            "device": str(device), "pretrained": not args.from_scratch,
            "seed": args.seed, "batch_size": args.batch_size, "lr": args.lr,
            "history": history,
        }, indent=2) + "\n", encoding="utf-8")
        print(f"epoch {epoch}: loss {result['train_loss']:.4f}, validation macro recall {result['macro_recall']:.3f}", flush=True)


def load_model(path, device):
    state = torch.load(path, map_location="cpu", weights_only=True)
    if state.get("format") != FORMAT:
        raise ValueError("Use a checkpoint made by this camera trainer.")
    labels = state["labels"]
    model = network(labels).to(device)
    model.load_state_dict(state["state_dict"])
    return model.eval(), labels


@torch.inference_mode()
def video_prediction(model, labels, video, device, threshold, start=0.0, end=None):
    cap = cv2.VideoCapture(str(video))
    try:
        native_fps = cap.get(cv2.CAP_PROP_FPS)
        if not cap.isOpened() or not math.isfinite(native_fps) or native_fps <= 0:
            raise ValueError(f"Could not read the video or its frame rate: {video}")
        frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
        stop = math.ceil(end * native_fps) if end is not None else None
        if math.isfinite(frame_count) and frame_count > 0:
            stop = min(stop, int(frame_count)) if stop is not None else int(frame_count)
        first = round(start * native_fps)
        if stop is not None and first >= stop:
            raise ValueError(f"Empty video section: {video}")
        stride = max(1, math.ceil(native_fps / 6), math.ceil((stop - first) / 48) if stop is not None else 1)
        if first and not cap.set(cv2.CAP_PROP_POS_FRAMES, first):
            raise ValueError(f"Could not seek to the clip start: {video}")
        frames = []
        index = first
        while len(frames) < 48 and (stop is None or index < stop) and cap.grab():
            if (index - first) % stride == 0:
                ok, frame = cap.retrieve()
                if not ok:
                    break
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                frames.append(image_tensor(Image.fromarray(rgb)))
            index += 1
    finally:
        cap.release()
    if not frames:
        raise ValueError(f"No usable frames: {video}")
    probabilities = torch.cat([
        model(batch.to(device)).softmax(dim=1).cpu()
        for batch in torch.stack(frames).split(16)
    ]).mean(dim=0)
    values, indices = probabilities.topk(min(3, len(labels)))
    scores = [{"label": labels[i], "score": p} for p, i in zip(values.tolist(), indices.tolist())]
    return {
        "prediction": scores[0]["label"] if scores[0]["score"] >= threshold else UNCERTAIN,
        "frames": len(frames), "top_scores": scores,
    }


def evaluate(args, model, labels, device):
    rows = read_csv(args.manifest, {"file_path", "label", "signer_id", "session_id"})
    if not rows:
        raise ValueError("Evaluation manifest is empty.")
    predictions, seen = [], set()
    totals, correct = Counter(), Counter()
    accepted_signs = false_positives = 0
    for row in rows:
        label = row["label"]
        if label not in labels and label != NO_SIGN:
            raise ValueError(f"Label {label!r} is not in this model's vocabulary.")
        if not row["signer_id"] or not row["session_id"]:
            raise ValueError("Every test row needs a signer_id and session_id.")
        start = float(row.get("start_seconds") or 0)
        end = float(row["end_seconds"]) if row.get("end_seconds") else None
        if not math.isfinite(start) or start < 0 or (end is not None and (not math.isfinite(end) or end <= start)):
            raise ValueError(f"Invalid timestamps for {row['file_path']}.")
        video = path_under(args.videos, row["file_path"])
        key = (video, start, end)
        if key in seen:
            raise ValueError(f"Duplicate clip entry: {row['file_path']}.")
        seen.add(key)
        result = video_prediction(model, labels, video, device, args.threshold, start, end)
        pred = result["prediction"]
        totals[label] += 1
        if label == NO_SIGN:
            false_positives += pred != UNCERTAIN
        else:
            correct[label] += pred == label
            accepted_signs += pred != UNCERTAIN
        predictions.append({**row, **result})
    signs = {k: v for k, v in sorted(totals.items()) if k != NO_SIGN}
    sign_count = sum(signs.values())
    return {
        "signers": len({r["signer_id"] for r in rows}), "clips": len(rows),
        "threshold": args.threshold, "signed_clips": sign_count,
        "sign_accuracy_including_rejections": sum(correct.values()) / sign_count if sign_count else None,
        "coverage_on_signed_clips": accepted_signs / sign_count if sign_count else None,
        "macro_recall": sum(correct[k] / n for k, n in signs.items()) / len(signs) if signs else None,
        "no_sign_false_positive_rate": false_positives / totals[NO_SIGN] if totals[NO_SIGN] else None,
        "per_class": {k: {"correct": correct[k], "count": n} for k, n in signs.items()},
        "predictions": predictions,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    fit = subs.add_parser("train")
    score = subs.add_parser("evaluate")
    predict = subs.add_parser("predict")
    for cmd in (fit, score, predict):
        cmd.add_argument("--device", choices=("auto", "mps", "cpu", "cuda"), default="auto")
    fit.add_argument("--data", type=Path, required=True)
    fit.add_argument("--output", type=Path, required=True)
    fit.add_argument("--epochs", type=int, default=8)
    fit.add_argument("--batch-size", type=int, default=32)
    fit.add_argument("--lr", type=float, default=0.0003)
    fit.add_argument("--seed", type=int, default=2026)
    fit.add_argument("--from-scratch", action="store_true")
    for cmd in (score, predict):
        cmd.add_argument("--checkpoint", type=Path, required=True)
        cmd.add_argument("--threshold", type=float, default=0.6)
    score.add_argument("--videos", type=Path, required=True)
    score.add_argument("--manifest", type=Path, required=True)
    score.add_argument("--output", type=Path, required=True)
    predict.add_argument("--video", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.action == "train":
            if args.epochs < 1 or args.batch_size < 2 or not (math.isfinite(args.lr) and args.lr > 0):
                parser.error("Use positive epochs and learning rate and a batch size of at least two.")
            if args.output.exists():
                parser.error("Training output already exists. Use a fresh directory.")
            train(args)
            return
        if not 0 <= args.threshold <= 1:
            parser.error("--threshold must be between 0 and 1.")
        device = device_for(args.device)
        model, labels = load_model(args.checkpoint, device)
        if args.action == "predict":
            print(json.dumps(video_prediction(model, labels, args.video, device, args.threshold), indent=2))
        else:
            result = evaluate(args, model, labels, device)
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as file:
                file.write(json.dumps(result, indent=2) + "\n")
            print(json.dumps({k: v for k, v in result.items() if k != "predictions"}, indent=2))
    except (ValueError, OSError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
