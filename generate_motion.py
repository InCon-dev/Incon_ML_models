"""Generate an experimental text-conditioned motion sample, without rendering.

Released weights have not been adapted to NSL. No dictionary/keyframes are used
by this text-only research command. Output is not validated signing.
"""

import argparse
import gc
import json
from pathlib import Path

import numpy as np
from generation_runtime import ROOT, CHANNELS, conditioning, load_stream, torch


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--text", required=True)
    p.add_argument("--language-tag", required=True, help="Training-data language tag, e.g. ASL; NSL needs fine-tuning")
    p.add_argument("--device", choices=["cpu", "mps", "cuda"], default="cpu")
    p.add_argument("--frames", type=int, default=96)
    p.add_argument("--steps", type=int, default=50)
    p.add_argument("--seed", type=int, default=123)
    p.add_argument("--out", type=Path, default=ROOT / "outputs/experimental-motion.npz")
    args = p.parse_args()
    if args.frames < 32 or args.frames > 304 or args.frames % 16:
        p.error("--frames must be a multiple of 16 between 32 and 304")
    if not 1 <= args.steps <= 200:
        p.error("--steps must be between 1 and 200")
    torch.manual_seed(args.seed)
    text = f"<{args.language_tag}> {args.text}"
    samples = {}
    for stream, channels in CHANNELS.items():
        print(f"Generating {stream}...", flush=True)
        model = load_stream(stream, args.device)
        batch = 2 if stream == "hand" else 1
        cond = conditioning(text, batch, channels, args.frames, args.device)
        with torch.inference_mode():
            # Text is constant across integration steps; encode it once.
            embedding = model.encode_text(cond["y"]["text"])
            model.encode_text = lambda texts: embedding
            x = torch.randn(batch, channels, args.frames, device=args.device)
            for step in range(args.steps):
                t = torch.full((batch,), step / args.steps, device=args.device)
                x = x + model(x, t, **cond) / args.steps
            assert torch.isfinite(x).all().item(), stream
            samples[stream] = x.cpu().numpy()
        del x, embedding, cond, model
        gc.collect()
        if args.device == "mps":
            torch.mps.empty_cache()
    metadata = {
        "model": "SignSparK", "text": args.text, "language_tag": args.language_tag,
        "frames": args.frames, "steps": args.steps, "seed": args.seed,
        "conditioning": "text_only_no_retrieved_keyframes",
        "sampling": "Euler integration of upstream learned vector field",
        "hand_convention": "both samples in trained right-hand frame; convert left before SMPL-X rendering",
        "nsl_finetuned": False, "signing_quality_validated": False, "avatar_rendered": False,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(args.out, **samples, metadata=json.dumps(metadata))
    print(f"Saved experimental motion to {args.out}", flush=True)


if __name__ == "__main__":
    main()
