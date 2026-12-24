"""Build a labelled contact sheet from a folder of images.

Usage:
    python contact_sheet.py --src <folder> --out <png> [--cols 4] [--cell 360]
"""

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cols", type=int, default=4)
    ap.add_argument("--cell", type=int, default=360)
    args = ap.parse_args()

    files = sorted(p for p in Path(args.src).iterdir() if p.suffix.lower() in EXTS)
    if not files:
        raise SystemExit("no images found")

    cell, label_h = args.cell, 22
    cell_h = int(cell * 1.5)
    rows = (len(files) + args.cols - 1) // args.cols
    sheet = Image.new("RGB", (args.cols * cell, rows * (cell_h + label_h)), "white")
    draw = ImageDraw.Draw(sheet)

    for i, path in enumerate(files):
        img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        print(f"{i + 1:02d} {path.name} {img.size[0]}x{img.size[1]}")
        thumb = ImageOps.contain(img, (cell - 8, cell_h - 8))
        x = (i % args.cols) * cell
        y = (i // args.cols) * (cell_h + label_h)
        sheet.paste(thumb, (x + (cell - thumb.width) // 2, y + label_h + (cell_h - thumb.height) // 2))
        draw.text((x + 6, y + 4), f"{i + 1:02d}  {path.name[:40]}", fill="black")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    sheet.save(args.out)
    print(f"SAVED {args.out} {sheet.size}")


if __name__ == "__main__":
    main()
