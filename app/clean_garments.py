"""Remove the backdrop from rack-style garment crops and put them on white.

Card-style crops are already clean and are copied unchanged.

Usage:
    python clean_garments.py --prepared <dir> [--model isnet-general-use]

Reads  <prepared>/garments/*.png + manifest.json
Writes <prepared>/garments_clean/*.png
"""

import argparse
import json
import shutil
from pathlib import Path

import cv2
import numpy as np
from PIL import Image
from rembg import new_session, remove


def keep_largest(alpha: np.ndarray) -> np.ndarray:
    """Drop everything except the biggest opaque blob (removes slivers of the second view)."""
    solid = (alpha > 128).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(solid, connectivity=8)
    if n <= 2:
        return alpha
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    keep = cv2.dilate((labels == best).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    return np.where(keep, alpha, 0).astype(np.uint8)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prepared", required=True)
    ap.add_argument("--model", default="isnet-general-use")
    ap.add_argument("--ids", type=int, nargs="*", help="only redo these garment ids")
    args = ap.parse_args()

    prepared = Path(args.prepared)
    src_dir, dst_dir = prepared / "garments", prepared / "garments_clean"
    dst_dir.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((prepared / "manifest.json").read_text(encoding="utf-8"))

    session = new_session(args.model, providers=["CPUExecutionProvider"])

    for g in manifest["garments"]:
        src, dst = src_dir / g["file"], dst_dir / g["file"]
        if args.ids and g["id"] not in args.ids:
            continue
        if g["layout"] != "rack":
            shutil.copyfile(src, dst)
            print(f"COPY  {g['file']}")
            continue
        rgb = Image.open(src).convert("RGB")
        cut = remove(rgb, session=session)  # RGBA
        rgba = np.array(cut)
        alpha = keep_largest(rgba[..., 3])
        a = (alpha.astype(np.float32) / 255.0)[..., None]
        white = np.full_like(rgba[..., :3], 255)
        out = (rgba[..., :3].astype(np.float32) * a + white.astype(np.float32) * (1 - a)).astype(np.uint8)
        out = cv2.copyMakeBorder(out, 30, 30, 30, 30, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        Image.fromarray(out).save(dst)
        print(f"CLEAN {g['file']} coverage={float((alpha > 128).mean()):.2f}")


if __name__ == "__main__":
    main()
