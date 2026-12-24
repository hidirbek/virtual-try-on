"""Build the kiosk catalogue from the prepared garment cut-outs.

Copies the chosen garment images into <out>/images (painting over price tags on the
rack-style ones) and writes <out>/catalog.json, which the kiosk reads and you can edit by hand.
If catalog.json is already there, its entries are left exactly as they are and only garments
that are missing from it are added; --force rebuilds it from scratch.

Dresses carry "model": "flux" and a "prompt": the English sentence that tells the second
model what to do. After adding or changing a prompt, run prepare_dresses.py.

Usage:
    python build_catalog.py --prepared <dir> --out <dir> [--force]
"""

import argparse
import json
from pathlib import Path

import cv2
import numpy as np

# Names, article codes and prices exactly as printed on the DILMUSS JUMA banners (so'm).
# "enabled": only garments whose try-on came out faithful are switched on.
ITEMS = [
    {"id": 2, "name": "Charm pidjak tugmali", "code": "BLZ-52153", "old_price": 425000, "price": 145000, "enabled": True},
    {"id": 10, "name": "Kofta", "code": "AU26-89543", "old_price": 195000, "price": 115000, "enabled": True},
    {"id": 16, "name": "Kurtka ZARA", "code": "AW26-60007", "old_price": 335000, "price": 245000, "enabled": True},
    {"id": 11, "name": "Klassik palto", "code": "AW26-10800-990", "old_price": 445000, "price": 299000, "enabled": True},
    {"id": 15, "name": "Klassik palto", "code": "AW26-72226-990-ST", "old_price": None, "price": 235000, "enabled": True},
    {"id": 1, "name": "Kardigan", "code": "AU26-60782", "old_price": 165000, "price": 99000, "enabled": False},
    {"id": 3, "name": "Kofta marvarid", "code": "AW26-15662", "old_price": 185000, "price": 99000, "enabled": False},
    {"id": 7, "name": "Kardigan", "code": "AW26-49961", "old_price": 265000, "price": 199000, "enabled": False},
    {"id": 13, "name": "Klassik palto", "code": "AW26-43593-990-ST", "old_price": None, "price": 299000, "enabled": False},
]

# Long dresses go to the second model (FLUX.2 klein), which is told in words what to do.
# It takes the length from these words, not from the picture, and holds a colour better
# when the colour code is spelled out - so each dress says both.
# The last sentence stops the model from inventing trousers under the dress.
LONG = (
    "The dress is ankle-length and covers her legs completely, exactly as in image 2: same fabric, cut and details. "
    "Below the hem only her ankles and shoes show."
)
KEEP = "Keep her face, hair, pose, hands, body shape and the background exactly as in image 1."


def dress_prompt(what: str, colour: str) -> str:
    return f"The woman in image 1 is wearing {what} from image 2. {LONG} {colour} {KEEP}"


ITEMS += [
    {
        "id": 4, "name": "Koʻylak plashovka zamokligi", "code": "AU26-39723", "old_price": 415000, "price": 175000,
        "enabled": True, "model": "flux",
        "prompt": dress_prompt(
            "the long zip-front dress",
            "The dress colour is deep red #7e2221, the same shade as in image 2, not brown.",
        ),
    },
    {
        "id": 6, "name": "Koʻylak vetrovka koja", "code": "AU26-13686", "old_price": 495000, "price": 245000,
        "enabled": True, "model": "flux",
        "prompt": dress_prompt(
            "the outfit: a long grey dress with a cropped black leather jacket over it,",
            "The dress colour is mid grey #8f8f8d and the jacket is black.",
        ),
    },
    {
        "id": 8, "name": "Koʻylak vetrovka gul", "code": "AU26-99657", "old_price": 495000, "price": 245000,
        "enabled": True, "model": "flux",
        "prompt": dress_prompt(
            "the outfit: a long dark dress with a cropped blue floral jacket over it,",
            "The dress colour is charcoal #38373c and the jacket keeps the blue floral pattern of image 2.",
        ),
    },
    {
        "id": 12, "name": "Koʻylak nimchali", "code": "AU26-14053", "old_price": 415000, "price": 245000,
        "enabled": True, "model": "flux",
        "prompt": dress_prompt(
            "the long dress: dark brown with long sleeves and a taupe zip-front vest panel on the chest,",
            "The dress colour is dark brown #4d3a33 and the chest panel is taupe #a08173.",
        ),
    },
]


def paint_over_tag(img: np.ndarray) -> tuple[np.ndarray, int]:
    """Hide the hanging price tag: the biggest white patch that sits inside the garment."""
    lo, hi = img.min(axis=2).astype(np.int16), img.max(axis=2).astype(np.int16)
    white = ((lo >= 200) & (hi - lo < 26)).astype(np.uint8)  # light and colourless
    white = cv2.morphologyEx(white, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))  # bridge barcode print
    n, labels, stats, _ = cv2.connectedComponentsWithStats(white, connectivity=8)
    h, w = white.shape
    best, best_area = 0, 0
    for i in range(1, n):
        x, y, bw, bh, area = (int(v) for v in stats[i])
        touches_edge = x == 0 or y == 0 or x + bw >= w or y + bh >= h
        if touches_edge or area < 800 or area > 0.05 * h * w:
            continue
        if area > best_area:
            best, best_area = i, area
    if not best:
        return img, 0
    mask = cv2.dilate((labels == best).astype(np.uint8) * 255, np.ones((13, 13), np.uint8))
    return cv2.inpaint(img, mask, 7, cv2.INPAINT_TELEA), best_area


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prepared", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--force", action="store_true", help="replace an existing catalog.json")
    args = ap.parse_args()

    prepared, out = Path(args.prepared), Path(args.out)
    catalog = []
    if (out / "catalog.json").exists() and not args.force:
        # catalog.json is edited by hand afterwards: keep what is there, only add what is missing.
        catalog = json.loads((out / "catalog.json").read_text(encoding="utf-8"))
        print(f"kept {len(catalog)} existing entries")
    have = {entry["id"] for entry in catalog}
    (out / "images").mkdir(parents=True, exist_ok=True)
    manifest = json.loads((prepared / "manifest.json").read_text(encoding="utf-8"))
    by_id = {g["id"]: g for g in manifest["garments"]}

    for item in ITEMS:
        if item["id"] in have:
            continue
        g = by_id[item["id"]]
        src = prepared / "garments_clean" / g["file"]
        img = cv2.imdecode(np.fromfile(str(src), dtype=np.uint8), cv2.IMREAD_COLOR)
        tag_area = 0
        if g["layout"] == "rack":
            img, tag_area = paint_over_tag(img)
        cv2.imencode(".png", img)[1].tofile(str(out / "images" / g["file"]))
        catalog.append({**item, "category": g["category"], "image": g["file"]})
        print(f"g{item['id']:02d} {item['name']:22s} enabled={item['enabled']} tag_px={tag_area}")

    (out / "catalog.json").write_text(json.dumps(catalog, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"SAVED {out / 'catalog.json'}")


if __name__ == "__main__":
    main()
