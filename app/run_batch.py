"""Try every prepared garment on a person photo and save result + comparison strips.

Usage:
    python run_batch.py --weights-dir <dir> --prepared <dir> --out <dir> \
        [--steps 20] [--start 1] [--end 16] [--person 0]

--person 0 alternates between the available person photos (odd garment -> p01, even -> p02).
Existing results are skipped, so the batch can be resumed.
"""

import argparse
import json
import time
from pathlib import Path

import torch
from PIL import Image, ImageOps


def strip(person: Image.Image, garment: Image.Image, result: Image.Image, height: int = 864) -> Image.Image:
    """Side-by-side: person | garment | result."""
    tiles = []
    for img in (person, garment, result):
        tiles.append(ImageOps.contain(img, (10_000, height)))
    gap = 12
    width = sum(t.width for t in tiles) + gap * (len(tiles) - 1)
    canvas = Image.new("RGB", (width, height), "white")
    x = 0
    for t in tiles:
        canvas.paste(t, (x, (height - t.height) // 2))
        x += t.width + gap
    return canvas


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--weights-dir", required=True)
    ap.add_argument("--prepared", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--steps", type=int, default=20)
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--end", type=int, default=999)
    ap.add_argument("--person", type=int, default=0)
    ap.add_argument("--ids", type=int, nargs="*", help="only these garment ids")
    ap.add_argument("--garment-subdir", default="garments", help="folder inside --prepared with garment images")
    ap.add_argument("--masked", action="store_true", help="mask the worn clothes first (needed for long dresses)")
    ap.add_argument("--suffix", default="", help="appended to result file names")
    ap.add_argument("--guidance", type=float, default=1.5, help="how strongly to follow the garment image")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    prepared = Path(args.prepared)
    out = Path(args.out)
    (out / "compare").mkdir(parents=True, exist_ok=True)
    manifest = json.loads((prepared / "manifest.json").read_text(encoding="utf-8"))
    people = {p["id"]: prepared / "people" / p["file"] for p in manifest["people"]}

    jobs = []
    for g in manifest["garments"]:
        if not (args.start <= g["id"] <= args.end):
            continue
        if args.ids and g["id"] not in args.ids:
            continue
        pid = args.person or (1 if g["id"] % 2 else 2)
        name = f"r{g['id']:02d}_{g['slug']}_p{pid:02d}{args.suffix}"
        if (out / f"{name}.png").exists():
            print(f"SKIP {name} (exists)", flush=True)
            continue
        jobs.append((g, pid, name))
    if not jobs:
        print("nothing to do")
        return

    from fashn_vton import TryOnPipeline

    pipeline = TryOnPipeline(weights_dir=args.weights_dir)

    for g, pid, name in jobs:
        person = Image.open(people[pid]).convert("RGB")
        garment = Image.open(prepared / args.garment_subdir / g["file"]).convert("RGB")
        torch.cuda.synchronize() if torch.cuda.is_available() else None
        t0 = time.perf_counter()
        result = pipeline(
            person_image=person,
            garment_image=garment,
            category=g["category"],
            garment_photo_type="flat-lay",
            num_timesteps=args.steps,
            segmentation_free=not args.masked,
            guidance_scale=args.guidance,
            seed=args.seed,
        ).images[0]
        dt = time.perf_counter() - t0
        result.save(out / f"{name}.png")
        strip(person, garment, result).save(out / "compare" / f"{name}.jpg", quality=90)
        print(f"DONE {name} category={g['category']} layout={g['layout']} seconds={dt:.1f} size={result.size}", flush=True)


if __name__ == "__main__":
    main()
