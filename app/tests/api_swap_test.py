"""Drive the running kiosk through its API: dress, top, dress again - the two models must
take turns on the graphics card and every result must come back.

Usage: api_swap_test.py <person photo> <out dir> [--port 8000]
Prints one line per try-on (seconds, model on the card, how the progress ring moved) and
saves each result picture. Exit code 1 if anything failed.
"""

import argparse
import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path


def call(url: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=30) as res:
        body = res.read()
    return body


def multipart(fields: dict[str, str], photo: bytes) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="photo.png"\r\n'
        f"Content-Type: image/png\r\n\r\n".encode() + photo + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("person")
    ap.add_argument("out")
    ap.add_argument("--port", type=int, default=8000)
    args = ap.parse_args()
    base = f"http://127.0.0.1:{args.port}"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    photo = Path(args.person).read_bytes()
    session = uuid.uuid4().hex

    catalog = json.loads(call(f"{base}/api/catalog"))
    tops = [i for i in catalog if i["group"] == "top"]
    dresses = [i for i in catalog if i["group"] == "dress"]
    print(f"CATALOG tops={[i['id'] for i in tops]} dresses={[i['id'] for i in dresses]}", flush=True)
    if not tops or not dresses:
        sys.exit("the catalogue must offer at least one top and one dress")

    ok = True
    for item in (dresses[0], tops[0], dresses[-1], dresses[0]):
        body, content_type = multipart({"garment_id": str(item["id"]), "session": session}, photo)
        started = time.perf_counter()
        job_id = json.loads(call(f"{base}/api/tryon", body, {"Content-Type": content_type}))["job_id"]
        ring = []
        while True:
            time.sleep(0.5)
            job = json.loads(call(f"{base}/api/jobs/{job_id}"))
            if job["status"] in ("done", "error"):
                break
            ring.append(job["progress"])
        took = time.perf_counter() - started
        status = json.loads(call(f"{base}/api/status"))
        backwards = any(b < a for a, b in zip(ring, ring[1:]))
        line = (
            f"{item['group']:5s} id={item['id']:<2d} {job['status']} {took:5.1f}s on_card={status['on_card']} "
            f"ring={'BACKWARDS ' if backwards else ''}{' '.join(f'{p:.2f}' for p in ring[:: max(1, len(ring) // 8)])}"
        )
        if job["status"] == "done":
            picture = call(f"{base}/api/jobs/{job_id}/result")
            (out / f"{item['group']}_{item['id']}_{len(list(out.glob('*.jpg')))}.jpg").write_bytes(picture)
            line += f" bytes={len(picture)}"
        else:
            ok = False
            line += f" ERROR {job['error'][:200]}"
        ok = ok and not backwards and status["on_card"] == ("flux" if item["group"] == "dress" else "fashn")
        print(line, flush=True)

    forgotten = json.loads(call(f"{base}/api/sessions/{session}", method="DELETE"))["forgotten"]
    left = json.loads(call(f"{base}/api/status"))["results_in_memory"]
    print(f"END forgotten={forgotten} results_left={left}", flush=True)
    sys.exit(0 if ok and left == 0 else 1)


if __name__ == "__main__":
    main()
