"""Speed / memory check for FASHN VTON v1.5 on this machine.

Usage:
    python bench.py --weights-dir <dir> --person <img> --garment <img> \
        --category tops --out <dir> [--photo-type model] [--steps 30 20]
"""

import argparse
import time
from pathlib import Path

import torch
from PIL import Image


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weights-dir", required=True)
    ap.add_argument("--person", required=True)
    ap.add_argument("--garment", required=True)
    ap.add_argument("--category", required=True, choices=["tops", "bottoms", "one-pieces"])
    ap.add_argument("--photo-type", default="model", choices=["model", "flat-lay"])
    ap.add_argument("--out", required=True)
    ap.add_argument("--steps", type=int, nargs="+", default=[30, 20])
    ap.add_argument("--tag", default="result")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    cuda = torch.cuda.is_available()
    print(f"torch {torch.__version__} | cuda={cuda}", flush=True)
    if cuda:
        props = torch.cuda.get_device_properties(0)
        print(f"gpu: {props.name} | {props.total_memory / 2**30:.1f} GB", flush=True)

    from fashn_vton import TryOnPipeline

    t0 = time.perf_counter()
    pipeline = TryOnPipeline(weights_dir=args.weights_dir)
    print(f"LOAD_SECONDS {time.perf_counter() - t0:.1f}", flush=True)
    if cuda:
        print(f"VRAM_AFTER_LOAD_GB {torch.cuda.memory_allocated() / 2**30:.2f}", flush=True)

    person = Image.open(args.person).convert("RGB")
    garment = Image.open(args.garment).convert("RGB")
    print(f"person {person.size} | garment {garment.size}", flush=True)

    for i, steps in enumerate(args.steps):
        if cuda:
            torch.cuda.reset_peak_memory_stats()
            torch.cuda.synchronize()
        t0 = time.perf_counter()
        result = pipeline(
            person_image=person,
            garment_image=garment,
            category=args.category,
            garment_photo_type=args.photo_type,
            num_timesteps=steps,
        )
        if cuda:
            torch.cuda.synchronize()
        dt = time.perf_counter() - t0
        peak = torch.cuda.max_memory_allocated() / 2**30 if cuda else 0.0
        path = out_dir / f"{args.tag}_{steps}steps.png"
        result.images[0].save(path)
        note = " (first run, includes warm-up)" if i == 0 else ""
        print(f"RUN steps={steps} seconds={dt:.1f} peak_vram_gb={peak:.2f} size={result.images[0].size}{note}", flush=True)
        print(f"SAVED {path}", flush=True)


if __name__ == "__main__":
    main()
