"""Cut clean garment images out of the DILMUSS promo banners and trim the person photos.

Two banner layouts are handled:
  * "card"  - garment on a white card next to discount text: found automatically
              (largest non-white blob inside the card; other blobs such as text are erased).
  * "rack"  - garment hanging in front of a dark backdrop next to a second view of itself:
              cut with a hand-measured box (the second view cannot be separated automatically).

Usage:
    python prep_inputs.py --garments <dir> --people <dir> --out <dir>
"""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

# index (sorted file order, 1-based) -> (slug, category)
GARMENTS = {
    1: ("kardigan_jigarrang", "tops"),
    2: ("charm_pidjak", "tops"),
    3: ("kofta_marvarid", "tops"),
    4: ("koylak_qizil_zamokli", "one-pieces"),
    5: ("klassik_shim_qora", "bottoms"),
    6: ("koylak_vetrovka_koja", "one-pieces"),
    7: ("kardigan_kulrang_uzun", "tops"),
    8: ("koylak_vetrovka_gul", "one-pieces"),
    9: ("sport_kostyum", "one-pieces"),
    10: ("kofta_yashil", "tops"),
    11: ("palto_jigarrang", "tops"),
    12: ("koylak_nimchali", "one-pieces"),
    13: ("palto_kulrang_moyna", "tops"),
    14: ("shim_berry", "bottoms"),
    15: ("palto_bej", "tops"),
    16: ("kurtka_oq", "tops"),
}

# Hand-measured boxes (x0, y0, x1, y1) for the rack layout, in source pixels (1080x1350).
RACK_BOXES = {
    1: (285, 330, 930, 1080),
    3: (395, 370, 1000, 1015),
    5: (385, 335, 855, 1080),
    7: (355, 350, 880, 1135),
    9: (375, 370, 865, 1100),
    11: (315, 350, 915, 1075),
    13: (360, 340, 870, 1115),
    15: (320, 350, 905, 1095),
}

# Left edge (px) to cut the mirror reflection out of each person photo (sorted file order).
PERSON_LEFT_CUT = {1: 150, 2: 125}

EXTS = {".jpg", ".jpeg", ".png", ".webp"}


def list_images(folder: Path) -> list[Path]:
    return sorted(p for p in folder.iterdir() if p.suffix.lower() in EXTS)


def largest_component(mask: np.ndarray) -> tuple[np.ndarray, tuple[int, int, int, int]]:
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), connectivity=8)
    if n <= 1:
        raise ValueError("no component found")
    best = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    x, y, w, h = (int(stats[best, k]) for k in (cv2.CC_STAT_LEFT, cv2.CC_STAT_TOP, cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT))
    return labels == best, (x, y, x + w, y + h)


def cut_card(img: np.ndarray, pad: int = 30) -> np.ndarray:
    """Garment on a white card: isolate the biggest non-white blob."""
    white = img.min(axis=2) >= 238
    _, (cx0, cy0, cx1, cy1) = largest_component(white)
    inset = 6
    card = img[cy0 + inset : cy1 - inset, cx0 + inset : cx1 - inset].copy()

    ink = (card.min(axis=2) < 247).astype(np.uint8)
    ink = cv2.morphologyEx(ink, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    ink = cv2.dilate(ink, np.ones((9, 9), np.uint8))
    garment, (x0, y0, x1, y1) = largest_component(ink)

    card[(ink > 0) & ~garment] = 255  # erase text and decorations
    crop = card[y0:y1, x0:x1]
    return cv2.copyMakeBorder(crop, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--garments", required=True)
    ap.add_argument("--people", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    out = Path(args.out)
    (out / "garments").mkdir(parents=True, exist_ok=True)
    (out / "people").mkdir(parents=True, exist_ok=True)
    manifest = {"garments": [], "people": []}

    for i, path in enumerate(list_images(Path(args.garments)), start=1):
        slug, category = GARMENTS[i]
        img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
        if i in RACK_BOXES:
            x0, y0, x1, y1 = RACK_BOXES[i]
            crop, layout = img[y0:y1, x0:x1], "rack"
        else:
            crop, layout = cut_card(img), "card"
        dst = out / "garments" / f"g{i:02d}_{slug}.png"
        cv2.imencode(".png", crop)[1].tofile(str(dst))
        manifest["garments"].append(
            {"id": i, "slug": slug, "category": category, "layout": layout, "source": path.name, "file": dst.name}
        )
        print(f"g{i:02d} {layout:4s} {category:10s} {crop.shape[1]}x{crop.shape[0]} {slug}")

    for i, path in enumerate(list_images(Path(args.people)), start=1):
        img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
        crop = img[:, PERSON_LEFT_CUT.get(i, 0) :]
        dst = out / "people" / f"p{i:02d}.png"
        cv2.imencode(".png", crop)[1].tofile(str(dst))
        manifest["people"].append({"id": i, "source": path.name, "file": dst.name})
        print(f"p{i:02d} {crop.shape[1]}x{crop.shape[0]}")

    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"SAVED {out / 'manifest.json'}")


if __name__ == "__main__":
    main()
