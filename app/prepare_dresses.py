"""Prepare the dresses for the kiosk.

A dress in katalog/catalog.json has "model": "flux" and a "prompt" - the sentence that tells
the model how to dress the customer. Two things have to be made ready before the kiosk can
show a dress, and neither can be done while the kiosk is running:

  * the model's weights are rewritten once in a compact form (3.9 GB instead of 7.4 GB),
    which the kiosk can read straight onto the graphics card;
  * every new or changed sentence is read once by the text model (it needs the whole
    graphics card for that) and the result is saved in katalog/flux_prompts.pt.

Run it after adding a dress or changing a prompt, with the kiosk closed:
    python app/prepare_dresses.py
"""

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOG = ROOT / "katalog" / "catalog.json"
SAVED = ROOT / "katalog" / "flux_prompts.pt"
FLUX_DIR = ROOT / "weights" / "flux2-klein-4b"

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not look next to the script


def kiosk_is_running(port: int = 8000) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as res:
            return "model" in json.load(res)
    except Exception:  # noqa: BLE001 - nothing there
        return False


def main() -> None:
    import torch
    from flux_engine import compact_file, encode_prompts, make_compact

    dresses = [i for i in json.loads(CATALOG.read_text(encoding="utf-8")) if i.get("model") == "flux"]
    if not dresses:
        print("Katalogda koʻylak yoʻq (\"model\": \"flux\" yozilgan kiyim).")
        return
    missing_prompt = [i["code"] for i in dresses if not i.get("prompt", "").strip()]
    if missing_prompt:
        sys.exit(f"Bu koʻylaklarda \"prompt\" yozilmagan: {', '.join(missing_prompt)}")

    saved = torch.load(SAVED, weights_only=True) if SAVED.is_file() else {}
    todo = {str(i["id"]): i["prompt"] for i in dresses if saved.get(str(i["id"]), {}).get("prompt") != i["prompt"]}
    keep = {str(i["id"]): saved[str(i["id"])] for i in dresses if str(i["id"]) not in todo}
    need_compact = not compact_file(FLUX_DIR).is_file()
    if not todo and not need_compact and len(keep) == len(saved):
        print(f"Hammasi tayyor: {len(dresses)} ta koʻylak.")
        return

    if todo or need_compact:
        if not (FLUX_DIR / "transformer").is_dir():
            sys.exit(f"Model topilmadi: {FLUX_DIR}")
        if kiosk_is_running():
            sys.exit("Avval kioskni yoping (qora oynasini), keyin buni qayta ishga tushiring.")
    if need_compact:
        print("Model ixcham shaklga oʻtkazilmoqda (faqat bir marta, 1–2 daqiqa)...", flush=True)
        make_compact(FLUX_DIR)
    if todo:
        print(f"{len(todo)} ta koʻylak tayyorlanmoqda, yarim daqiqacha kuting...", flush=True)
        for key, embeds in encode_prompts(FLUX_DIR, todo).items():
            keep[key] = {"prompt": todo[key], "embeds": embeds}

    torch.save(keep, SAVED)
    print(f"Tayyor: {len(keep)} ta koʻylak. Endi kioskni ochishingiz mumkin.")


if __name__ == "__main__":
    main()
