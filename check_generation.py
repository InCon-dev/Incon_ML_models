"""Check real checkpoint loading and optional short forward passes, offline.

This verifies execution, not signing intelligibility or Nigerian Sign Language.
"""

import argparse
import gc
import json
import platform
import time
from datetime import datetime, timezone

from generation_runtime import ROOT, CHANNELS, conditioning, load_stream, torch


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--forward", action="store_true", help="Run a 32-frame forward pass per stream")
    p.add_argument("--device", choices=["cpu", "mps", "cuda"], default="cpu")
    args = p.parse_args()
    report = {
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "python": platform.python_version(), "torch": torch.__version__,
        "device": args.device, "offline": True,
        "nsl_quality_evaluated": False, "avatar_rendered": False,
        "streams": [],
    }
    for stream, channels in CHANNELS.items():
        started = time.monotonic()
        print(f"Loading {stream} with strict checkpoint matching...", flush=True)
        model = load_stream(stream, args.device)
        entry = {"stream": stream, "checkpoint_loaded": True, "strict_state_match": True,
                 "parameters": sum(v.numel() for v in model.parameters()), "forward_tested": False}
        if args.forward:
            with torch.inference_mode():
                x = torch.randn(1, channels, 32, device=args.device)
                output = model(x, torch.zeros(1, device=args.device),
                               **conditioning("ASL: Hello", 1, channels, 32, args.device))
                assert output.shape == x.shape, (stream, output.shape, x.shape)
                assert torch.isfinite(output).all().item(), stream
                entry.update(forward_tested=True, output_shape=list(output.shape), finite_output=True)
                del output, x
        entry["elapsed_seconds"] = round(time.monotonic() - started, 2)
        report["streams"].append(entry)
        print(json.dumps(entry), flush=True)
        del model
        gc.collect()
        if args.device == "mps":
            torch.mps.empty_cache()
    report["passed"] = True
    target = ROOT / "reports/generation-preflight.json"
    target.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Saved {target}", flush=True)


if __name__ == "__main__":
    main()
