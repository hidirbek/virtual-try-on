"""Experiment bench for FLUX.2 [klein] 4B try-on: try instruction wordings and garments
outside the kiosk, with a side-by-side sheet per result. The model itself lives in
flux_engine.py (shared with the kiosk). Close the kiosk first - both need the graphics card.

    encode   save the instruction sentences below (plus any --add NAME TEXT) as embeddings
    run      dress one person in each garment with a saved instruction

Usage:
    python flux_tryon.py encode --weights <dir> [--add NAME TEXT ...]
    python flux_tryon.py run --weights <dir> --person <img> --garments <img> [<img> ...]
                             --prompt dress --out <dir> [--fashn-dir <dir>] [--seed N] [--suffix S]
"""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not look next to the script

import torch  # noqa: E402
from flux_engine import FluxTryOn, encode_prompts, fit  # noqa: E402
from PIL import Image  # noqa: E402

KEEP = "Keep her face, hair, pose, hands, body shape and the background exactly as in image 1."

PROMPTS = {
    "garment": f"The woman in image 1 is wearing the garment from image 2, reproduced exactly as in "
    f"image 2: same colour, fabric, cut, details and length. {KEEP}",
    "dress": f"The woman in image 1 is wearing the long dress from image 2. The dress is ankle-length "
    f"and covers her legs completely, exactly as in image 2: same colour, fabric, cut and details. {KEEP}",
    "coat": f"The woman in image 1 is wearing the long coat from image 2. The coat reaches below her "
    f"knees, exactly as in image 2: same colour, fabric, collar, belt, buttons and length. {KEEP}",
}


def embeds_file(weights: Path) -> Path:
    return weights / "tryon_prompt_embeds.pt"


def encode(args: argparse.Namespace) -> None:
    weights = Path(args.weights)
    prompts = PROMPTS | {name: text for name, text in args.add or []}
    t0 = time.perf_counter()
    embeds = encode_prompts(weights, prompts)
    print(f"ENCODED {sorted(embeds)} seconds={time.perf_counter() - t0:.1f}", flush=True)
    torch.save({"prompts": prompts, "embeds": embeds}, embeds_file(weights))
    print(f"SAVED {embeds_file(weights)}", flush=True)


def strip(images: list[Image.Image], height: int = 864) -> Image.Image:
    cells = [im.resize((round(im.width * height / im.height), height), Image.LANCZOS) for im in images]
    sheet = Image.new("RGB", (sum(c.width for c in cells) + 12 * (len(cells) - 1), height), "white")
    x = 0
    for cell in cells:
        sheet.paste(cell, (x, 0))
        x += cell.width + 12
    return sheet


def run(args: argparse.Namespace) -> None:
    weights, out = Path(args.weights), Path(args.out)
    (out / "compare").mkdir(parents=True, exist_ok=True)
    saved = torch.load(embeds_file(weights), weights_only=True)
    if args.prompt not in saved["embeds"]:
        raise SystemExit(f"No saved instruction '{args.prompt}'. Saved: {sorted(saved['embeds'])}. Run 'encode' first.")
    embeds = saved["embeds"][args.prompt]

    t0 = time.perf_counter()
    flux = FluxTryOn(weights)
    print(f"LOAD_SECONDS={time.perf_counter() - t0:.1f}", flush=True)
    person = Image.open(args.person).convert("RGB")

    for garment_path in map(Path, args.garments):
        garment = Image.open(garment_path).convert("RGB")
        name = f"{garment_path.stem}_{Path(args.person).stem}_{args.prompt}{args.suffix}"
        torch.cuda.reset_peak_memory_stats()
        t0 = time.perf_counter()
        result = flux(person, garment, embeds, seed=args.seed)
        seconds = time.perf_counter() - t0
        result.save(out / f"{name}.png")

        panels = [fit(person, *FluxTryOn.PERSON_BOX), fit(garment, *FluxTryOn.GARMENT_BOX)]
        if args.fashn_dir:  # the dedicated try-on model's answer for the same pair, if there is one
            stem = f"r{garment_path.stem[1:3]}_*_{Path(args.person).stem}"
            for variant in ("_masked", "_clean", ""):  # its best attempt first
                old = sorted(Path(args.fashn_dir).glob(f"{stem}{variant}.png"))
                if old:
                    panels.append(Image.open(old[0]).convert("RGB"))
                    break
        panels.append(result)
        strip(panels).save(out / "compare" / f"{name}.jpg", quality=90)
        print(
            f"RUN {name} seconds={seconds:.1f} peak_vram_gb={torch.cuda.max_memory_allocated() / 2**30:.2f} "
            f"panels={len(panels)}",
            flush=True,
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="command", required=True)

    enc = sub.add_parser("encode")
    enc.add_argument("--weights", required=True)
    enc.add_argument("--add", nargs=2, action="append", metavar=("NAME", "TEXT"), help="an extra instruction to save")
    enc.set_defaults(func=encode)

    r = sub.add_parser("run")
    r.add_argument("--weights", required=True)
    r.add_argument("--person", required=True)
    r.add_argument("--garments", nargs="+", required=True)
    r.add_argument("--prompt", default="garment", help="name of a saved instruction")
    r.add_argument("--out", required=True)
    r.add_argument("--fashn-dir", default="")
    r.add_argument("--seed", type=int, default=42)
    r.add_argument("--suffix", default="")
    r.set_defaults(func=run)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
