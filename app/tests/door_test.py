"""Checks the kiosk's door to the internet (app/door.py) while the kiosk is running.

Part 1 talks to the door's port on this computer: nothing is served without the access key,
a wrong key is refused, the right key gives a cookie, too many wrong keys make that address
wait. Part 2 goes the whole way round through the public address: HTTPS, the web server, the
SSH connection, the door - and makes one real try-on picture through it.

The access key itself is typed only on this computer's own port; the public address is tried
with the cookie it gave, so the key never has to be sent across the internet by a test.

Usage:
    python app/tests/door_test.py <person photo> <output folder> [--skip-public]
Prints one line per check and exits 1 on the first failure. Part 1 ends by making this
computer's own address wait, so the test can be run again only after 10 minutes (or after
the kiosk is restarted). Shop screens are not affected: they are counted by their own address.
"""

import argparse
import io
import json
import sys
import time
import uuid
from pathlib import Path

import requests
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent.parent
WRONG = "AAAA-AAAA-AAAA"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("person", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--skip-public", action="store_true")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    cfg = json.loads((ROOT / "oyna_ulanish.json").read_text(encoding="utf-8"))
    key = (ROOT / "oyna_kalit.txt").read_text(encoding="utf-8").strip()
    door = f"http://127.0.0.1:{cfg['door_port']}"
    public = cfg["address"].rstrip("/")

    def get(base: str, path: str, cookie: str = "", **kwargs) -> requests.Response:
        headers = {"Cookie": cookie} if cookie else {}
        return requests.get(base + path, headers=headers, allow_redirects=False, timeout=30, **kwargs)

    def type_key(base: str, typed: str) -> requests.Response:
        return requests.post(base + "/kirish", data={"kalit": typed}, allow_redirects=False, timeout=30)

    def expect(condition: bool, what: str) -> None:
        if not condition:
            raise AssertionError(what)

    try:
        # ---------- part 1: the door's port on this computer ----------
        expect(get(door, "/").status_code == 303 and get(door, "/").headers["location"] == "/kirish", "the screen is served without a key")
        for path in ("/api/catalog", "/api/status", "/garments/g02_charm_pidjak.png"):
            expect(get(door, path).status_code == 401, f"{path} is served without a key")
        expect(get(door, "/app.js").status_code == 303, "the kiosk's code is served without a key")
        page = get(door, "/kirish")
        expect(page.status_code == 200 and "Kirish kaliti" in page.text, "the page that asks for the key is missing")
        for path in ("/brand/dilmuss-logo-white.svg", "/fonts/InstrumentSans-600.woff2"):
            expect(get(door, path).status_code == 200, f"{path}, which the key page uses, is not served")
        print("LOCKED_WITHOUT_KEY ok")

        refused = type_key(door, WRONG)
        expect(refused.status_code == 401 and "noto\u2018g\u2018ri" in refused.text, "a wrong key was not refused")
        expect("set-cookie" not in refused.headers, "a wrong key got a cookie")
        print("WRONG_KEY ok: refused")

        sloppy = " " + key.lower().replace("-", " ") + " "  # the way a person might type it
        accepted = type_key(door, sloppy)
        cookie_line = accepted.headers.get("set-cookie", "")
        expect(accepted.status_code == 303 and accepted.headers["location"] == "/", "the right key was not accepted")
        for part in ("HttpOnly", "Secure", "SameSite=lax", "Max-Age=31536000", "Path=/"):
            expect(part.lower() in cookie_line.lower(), f"the cookie lacks {part}")
        cookie = cookie_line.split(";")[0]
        expect(key not in cookie_line and key.replace("-", "") not in cookie_line, "the cookie carries the key itself")
        print("RIGHT_KEY ok: cookie is HttpOnly, Secure, SameSite, one year, and is not the key")

        expect(get(door, "/api/catalog", cookie).status_code == 200, "the cookie does not open the catalogue")
        expect(get(door, "/", cookie).status_code == 200, "the cookie does not open the screen")
        expect(get(door, "/kirish", cookie).status_code == 303, "a device with the key is asked again")
        expect(get(door, "/api/catalog", cookie[:-4] + "0000").status_code == 401, "an altered cookie was accepted")
        print("COOKIE ok: opens the kiosk; an altered one does not")

        statuses = [type_key(door, WRONG).status_code for _ in range(9)]
        expect(statuses[-1] == 429, f"many wrong keys were never slowed down: {statuses}")
        expect(type_key(door, key).status_code == 429, "the right key is accepted from an address that must wait")
        expect(get(door, "/api/catalog", cookie).status_code == 200, "a device that already has the key was locked out too")
        print(f"TOO_MANY_WRONG ok: {statuses.count(401) + 1} refusals, then that address must wait; devices with the key keep working")

        if args.skip_public:
            print("PASSED (public address not tried)")
            return 0

        # ---------- part 2: the whole way round ----------
        plain = requests.get(public.replace("https://", "http://") + "/", allow_redirects=False, timeout=30)
        expect(plain.status_code in (301, 308) and plain.headers["location"].startswith("https://"), "plain http is not sent to https")
        front = get(public, "/")
        expect(front.status_code == 303 and front.headers["location"] == "/kirish", "the public address serves the screen without a key")
        expect(get(public, "/api/catalog").status_code == 401, "the public address serves the catalogue without a key")
        expect("strict-transport-security" in front.headers, "no HSTS header")
        key_page = get(public, "/kirish")
        expect(key_page.status_code == 200 and "Kirish kaliti" in key_page.text, "the key page does not arrive through the public address")
        expect(type_key(public, WRONG).status_code == 401, "a wrong key was not refused through the public address")
        print("PUBLIC_LOCKED ok: https only, nothing without the key")

        status = get(public, "/api/status", cookie)
        expect(status.status_code == 200 and status.json()["door"]["connected"], f"status through the public address: {status.status_code}")
        catalog = get(public, "/api/catalog", cookie).json()
        dress = next(item for item in catalog if item["group"] == "dress")
        picture = get(public, dress["image"], cookie)
        expect(picture.status_code == 200 and picture.headers["content-type"].startswith("image/"), "a garment picture does not arrive")
        print(f"PUBLIC_WITH_KEY ok: status, {len(catalog)} garments, pictures")

        session = f"door-test-{uuid.uuid4().hex[:8]}"
        started = time.monotonic()
        with args.person.open("rb") as photo:
            sent = requests.post(
                public + "/api/tryon",
                headers={"Cookie": cookie},
                files={"photo": ("photo.jpg", photo, "image/jpeg")},
                data={"garment_id": dress["id"], "session": session},
                timeout=60,
            )
        expect(sent.status_code == 200, f"the photo was not accepted: {sent.status_code} {sent.text[:120]}")
        uploaded = time.monotonic() - started
        job_id = sent.json()["job_id"]
        while True:
            job = get(public, f"/api/jobs/{job_id}", cookie).json()
            if job["status"] in ("done", "error"):
                break
            expect(time.monotonic() - started < 240, "the try-on did not finish in 4 minutes")
            time.sleep(0.7)
        expect(job["status"] == "done", f"the try-on failed: {job.get('error')}")
        result = get(public, f"/api/jobs/{job_id}/result", cookie)
        image = Image.open(io.BytesIO(result.content))
        expect(result.status_code == 200 and image.width > 300, "the result is not a picture")
        (args.out / "result_through_public_address.jpg").write_bytes(result.content)
        requests.delete(public + f"/api/sessions/{session}", headers={"Cookie": cookie}, timeout=30)
        size_kb = args.person.stat().st_size // 1024
        print(f"PUBLIC_TRY_ON ok: {size_kb} KB photo sent in {uploaded:.1f} s, picture back after {time.monotonic() - started:.0f} s, {image.width}x{image.height}")
        print("PASSED")
        return 0
    except AssertionError as problem:
        print("FAILED:", problem)
        return 1


if __name__ == "__main__":
    sys.exit(main())
