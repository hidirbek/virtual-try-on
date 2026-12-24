"""DILMUSS try-on kiosk: local web server.

Serves the kiosk screen (app/web), the catalogue (katalog/) and runs two try-on models on
this computer's graphics card:

    FASHN VTON v1.5   tops, jackets, coats (the default)
    FLUX.2 klein 4B   long dresses - catalogue entries with "model": "flux"

The card holds one model at a time; the server swaps them when a customer moves between
tops and dresses. The tops model waits in ordinary memory (2 GB, back on the card in a
second). The dress model is bigger, so it is let go instead and read from disk again for
the next dress - keeping both in memory left a 16 GB laptop with nothing free.

Customer photos and results live in memory only - nothing is written to disk, and a result
is forgotten when the session ends.

Usage:
    python app/server.py [--port 8000] [--open]

Settings (environment variables):
    TRYON_STEPS   sampling steps per image for tops, default 20 (more = slower, cleaner)

Optional files next to the project (neither is in git):
    bot_token.txt        the Telegram bot starts too (app/bot.py)
    oyna_ulanish.json    the kiosk also gets a public address, behind an access key (app/door.py)
"""

import argparse
import io
import json
import logging
import os
import sys
import threading
import time
import urllib.request
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
WEB_DIR = ROOT / "app" / "web"
CATALOG_DIR = ROOT / "katalog"
WEIGHTS_DIR = ROOT / "weights"
FLUX_DIR = WEIGHTS_DIR / "flux2-klein-4b"
FLUX_COMPACT = FLUX_DIR / "transformer_fp8.safetensors"  # both written by prepare_dresses.py
FLUX_PROMPTS = CATALOG_DIR / "flux_prompts.pt"

sys.path.insert(0, str(Path(__file__).resolve().parent))  # python -I does not look next to the script

import door  # noqa: E402 - the optional public address and its access key

STEPS = int(os.environ.get("TRYON_STEPS", "20"))

# Every model file is already on this computer: start without asking the internet for updates.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
MAX_UPLOAD_BYTES = 12 * 1024 * 1024
MAX_PHOTO_SIDE = 1536
MAX_RESULTS_KEPT = 6  # finished results nobody has fetched or ended yet
MAX_WAITING = 12  # photos queued or running; one more is turned away (about 5 minutes of work)
BOT_TOKEN_FILE = ROOT / "bot_token.txt"  # written by "Botni ochish.bat"; with it the Telegram bot starts too

log = logging.getLogger("kiosk")


@dataclass
class Job:
    id: str
    session: str  # the customer session (one screen, one customer) that asked for it
    model: str  # "fashn" or "flux"
    status: str = "queued"  # queued | running | done | error
    phase: str = ""  # while running: "preparing" (its model is moving onto the card) | "sampling"
    phase_started: float = 0.0
    prepare_expected: float = 0.0  # seconds this job spends getting its model onto the card
    step: int = 0
    total: int = STEPS
    seconds: float = 0.0
    error: str = ""
    result: Optional[bytes] = None


class Models:
    """Both try-on models. `bring()` puts the one a job needs onto the graphics card."""

    def __init__(self) -> None:
        self.status = "loading"  # loading | ready | error - about the default model, at start-up
        self.error = ""
        self.fashn = None
        self.flux = None  # loaded only while the card holds it
        self.on_card = ""  # which model the graphics card holds now: "fashn" or "flux"
        self.current: Optional[Job] = None
        # Typical seconds, corrected after every run; they only pace the progress ring.
        self.expect = {"fashn": 33.0, "flux": 14.0, "to_fashn": 1.5, "to_flux": 6.0}
        self._prompts: dict = {}
        self._prompts_mtime = 0.0

    def load(self) -> None:
        try:
            import onnxruntime

            # Pose detection falls back to the processor on this machine (its GPU build wants a
            # newer CUDA). That works; silence the alarming red errors it prints about it.
            onnxruntime.set_default_logger_severity(4)

            import fashn_vton.pipeline as fp
            from fashn_vton import TryOnPipeline

            fp.tqdm = self._progress  # report sampling steps to the running job
            self.fashn = TryOnPipeline(weights_dir=str(WEIGHTS_DIR))
            self.on_card = "fashn"
            self.status = "ready"
            print("Tayyor. Kiosk ishlayapti.", flush=True)
        except Exception as exc:  # noqa: BLE001 - surfaced to the screen via /api/status
            log.exception("model failed to load")
            self.status, self.error = "error", str(exc)

    def bring(self, model: str) -> None:
        """Put the model a job needs onto the card, taking the other one off first."""
        import gc

        import torch

        if model == "flux":
            self.fashn.tryon_model.to("cpu")
            torch.cuda.empty_cache()
            try:
                from flux_engine import FluxTryOn

                self.flux = FluxTryOn(FLUX_DIR)
            except Exception:
                self.fashn.tryon_model.to("cuda")  # tops must keep working
                raise
        else:
            self.flux = None
            gc.collect()
            torch.cuda.empty_cache()
            self.fashn.tryon_model.to("cuda")
        self.on_card = model

    def prompts(self) -> dict:
        """The prepared dress instructions, re-read when prepare_dresses.py has rewritten them."""
        try:
            mtime = FLUX_PROMPTS.stat().st_mtime
        except OSError:
            return {}
        if mtime != self._prompts_mtime:
            import torch

            self._prompts = torch.load(FLUX_PROMPTS, weights_only=True)
            self._prompts_mtime = mtime
        return self._prompts

    def dress_ready(self, item: dict) -> bool:
        saved = self.prompts().get(str(item["id"]))
        return bool(saved) and saved["prompt"] == item.get("prompt") and FLUX_COMPACT.is_file()

    def _progress(self, iterable, *_, total=None, **__):
        job = self.current
        for i, item in enumerate(iterable):
            if job:
                job.step, job.total = i, total or job.total
            yield item
        if job and total:
            job.step = total


models = Models()
jobs: dict[str, Job] = {}  # in the order they were asked for, which is the order they run in
worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tryon")
bot_state = {"name": ""}  # the Telegram bot's @username once it is connected


def waiting_jobs() -> list[Job]:
    return [job for job in list(jobs.values()) if job.status in ("queued", "running")]


def ahead_of(job: Job) -> int:
    """How many photos will be finished before this one is started."""
    count = 0
    for other in list(jobs.values()):
        if other is job:
            break
        if other.status in ("queued", "running"):
            count += 1
    return count


def read_catalog() -> list[dict]:
    """Re-read on every request so edits to catalog.json show up without a restart.
    A dress whose instruction has not been prepared yet is left out, not shown broken."""
    items = json.loads((CATALOG_DIR / "catalog.json").read_text(encoding="utf-8"))
    return [
        i
        for i in items
        if i.get("enabled")
        and (CATALOG_DIR / "images" / i["image"]).is_file()
        and (i.get("model") != "flux" or models.dress_ready(i))
    ]


def load_photo(data: bytes) -> Image.Image:
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    if max(img.size) > MAX_PHOTO_SIDE:
        img.thumbnail((MAX_PHOTO_SIDE, MAX_PHOTO_SIDE))
    return img


def photo_problem(person: Image.Image, group: str) -> str:
    """Why a customer's photo cannot give a usable picture ("" when it can): "no_person",
    "need_torso" (a selfie: the hips are not in the picture) or, for a dress, "need_full"
    (the feet are not in the picture).

    It asks the pose finder that the tops model already carries; half a second on the
    processor, and safe to run while the graphics card is busy with someone else's photo.
    Deliberately lenient: it does not count people, because the reflection in a shop mirror
    looks like a second person to it, and it lets a photo of a garment through, because a
    garment on a hanger has "shoulders" too. Thresholds come from trying it on real photos
    and on the same photos cut at the chest, the hips and the knees."""
    import numpy as np

    points, scores = models.fashn.pose_model.pose_estimation(np.ascontiguousarray(np.asarray(person)[..., ::-1]))
    # Body points in OpenPose order: 2/5 shoulders, 8/11 hips, 10/13 ankles.
    seen = scores[:, :14] > 0.3
    if not seen.any():
        return "no_person"

    def weight(i: int) -> float:  # the main person is the big, clearly seen one
        xy = points[i, :14][seen[i]]
        return float(scores[i, :14][seen[i]].sum() * np.ptp(xy[:, 0]) * np.ptp(xy[:, 1])) if len(xy) > 1 else 0.0

    main = max(range(len(scores)), key=weight)
    score, y = scores[main], points[main][:, 1] / person.height
    if int(seen[main].sum()) < 4 or max(score[2], score[5]) < 0.3:
        return "no_person"
    if max(score[8], score[11]) < 0.3:
        return "need_torso"
    # An ankle below the edge of the picture is still guessed, right on the edge and with a
    # middling score - so it has to be clearly seen and clearly inside the picture.
    if group == "dress" and not any(score[k] >= 0.5 and y[k] <= 0.97 for k in (10, 13)):
        return "need_full"
    return ""


def progress(job: Job) -> float:
    """How far a job is, 0..1, for the ring around the mirror."""
    if job.status == "done":
        return 1.0
    if job.status != "running":
        return 0.0
    now = time.perf_counter()
    share = job.prepare_expected / (job.prepare_expected + models.expect[job.model]) if job.prepare_expected else 0.0
    if job.phase == "preparing":
        return share * min(1.0, (now - job.phase_started) / job.prepare_expected)
    if job.step == 0:  # finding the body and pose, before the counted steps
        inner = min(0.08, (now - job.phase_started) * 0.02)
    else:
        inner = 0.08 + 0.9 * job.step / job.total
    return share + (1 - share) * inner


def run_job(job: Job, person: Image.Image, item: dict) -> None:
    if job.id not in jobs:  # session ended while it waited in the queue
        return
    models.current = job
    started = time.perf_counter()
    try:
        if models.on_card != job.model:
            job.prepare_expected = models.expect[f"to_{job.model}"]
            job.phase, job.phase_started, job.status = "preparing", started, "running"
            models.bring(job.model)
            models.expect[f"to_{job.model}"] = max(0.5, time.perf_counter() - started)

        job.phase, job.phase_started, job.status = "sampling", time.perf_counter(), "running"
        garment = Image.open(CATALOG_DIR / "images" / item["image"]).convert("RGB")
        if job.model == "flux":
            import flux_engine

            job.total = flux_engine.STEPS

            def on_step(step: int, total: int) -> None:
                job.step, job.total = step, total

            result = models.flux(person, garment, models.prompts()[str(item["id"])]["embeds"], on_step=on_step)
        else:
            result = models.fashn(
                person_image=person,
                garment_image=garment,
                category=item.get("category", "tops"),
                garment_photo_type="flat-lay",
                num_timesteps=STEPS,
            ).images[0]
        buf = io.BytesIO()
        result.save(buf, "JPEG", quality=93)
        job.result = buf.getvalue()
        job.status = "done"
        took = time.perf_counter() - job.phase_started
        models.expect[job.model] = 0.5 * models.expect[job.model] + 0.5 * took
    except Exception as exc:  # noqa: BLE001 - reported to the screen
        log.exception("try-on failed")
        job.status, job.error = "error", str(exc)
    finally:
        job.seconds = round(time.perf_counter() - started, 1)
        models.current = None
        if job.id not in jobs:
            job.result = None


@asynccontextmanager
async def lifespan(_: FastAPI):
    threading.Thread(target=models.load, name="model-load", daemon=True).start()
    yield
    worker.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="DILMUSS try-on kiosk", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(door.Door)  # asks for the access key, but only on the port the internet reaches


@app.get("/api/status")
def api_status() -> dict:
    return {
        "model": models.status,
        "error": models.error,
        "steps": STEPS,
        "results_in_memory": len(jobs),
        "on_card": models.on_card,
        "waiting": len(waiting_jobs()),
        "bot": bot_state["name"],
        "door": door.status(),
    }


@app.get("/api/catalog")
def api_catalog() -> list[dict]:
    return [
        {
            "id": i["id"],
            "name": i["name"],
            "code": i["code"],
            "price": i["price"],
            "old_price": i.get("old_price"),
            "image": f"/garments/{i['image']}",
            # A dress needs the customer's whole figure in the photo; a top is fine from the hips up.
            "group": "dress" if i.get("model") == "flux" else "top",
        }
        for i in read_catalog()
    ]


@app.post("/api/tryon")
async def api_tryon(
    photo: UploadFile = File(...),
    garment_id: int = Form(...),
    session: str = Form(..., min_length=8, max_length=64),
) -> dict:
    if models.status != "ready":
        raise HTTPException(503, "model is not ready yet")
    item = next((i for i in read_catalog() if i["id"] == garment_id), None)
    if item is None:
        raise HTTPException(404, "unknown garment")
    if len(waiting_jobs()) >= MAX_WAITING:
        raise HTTPException(429, "too many photos are waiting")
    data = await photo.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "photo is too large")
    try:
        person = load_photo(data)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, "not a readable image") from exc

    job = Job(id=uuid.uuid4().hex, session=session, model="flux" if item.get("model") == "flux" else "fashn")
    jobs[job.id] = job
    # Forget the oldest finished results. A photo that is still waiting is never dropped.
    finished = [j.id for j in list(jobs.values()) if j.status in ("done", "error")]
    for old in finished[:-MAX_RESULTS_KEPT]:
        jobs.pop(old, None)
    worker.submit(run_job, job, person, item)
    return {"job_id": job.id}


@app.post("/api/photo_check")
def api_photo_check(photo: UploadFile = File(...), group: str = Form("top")) -> dict:
    """Is this photo worth putting in the queue? Used by the Telegram bot, whose customers
    send whatever photo they have; the kiosk takes its own photos and guides the pose."""
    if models.status != "ready":
        raise HTTPException(503, "model is not ready yet")
    data = photo.file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "photo is too large")
    try:
        person = load_photo(data)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, "not a readable image") from exc
    return {"problem": photo_problem(person, "dress" if group == "dress" else "top")}


@app.get("/api/jobs/{job_id}")
def api_job(job_id: str) -> dict:
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "unknown job")
    return {
        "status": job.status,
        "ahead": ahead_of(job) if job.status == "queued" else 0,
        "progress": round(progress(job), 3),
        "step": job.step,
        "total": job.total,
        "seconds": job.seconds,
        "error": job.error,
    }


@app.get("/api/jobs/{job_id}/result")
def api_job_result(job_id: str) -> Response:
    job = jobs.get(job_id)
    if job is None or job.result is None:
        raise HTTPException(404, "no result")
    return Response(job.result, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.delete("/api/sessions/{session_id}")
def api_forget_session(session_id: str) -> dict:
    """End of a customer session: forget that session's results. Other screens are untouched."""
    mine = [job for job in jobs.values() if job.session == session_id]
    for job in mine:
        job.result = None
        jobs.pop(job.id, None)
    return {"forgotten": len(mine)}


class FreshStaticFiles(StaticFiles):
    """Files the browser must re-check on every load, so an updated screen or catalogue
    picture shows up at once instead of an old copy from the browser's cache."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/garments", FreshStaticFiles(directory=CATALOG_DIR / "images"), name="garments")
app.mount("/", FreshStaticFiles(directory=WEB_DIR, html=True), name="web")


def kiosk_already_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as res:
            return "model" in json.load(res)
    except Exception:  # noqa: BLE001 - nothing there, or not a kiosk
        return False


def bot_token() -> str:
    try:
        return BOT_TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def start_bot(port: int) -> None:
    """The Telegram bot runs inside this program when its key has been saved. It talks to the
    kiosk through the same local address the screen uses, so it shares the queue."""
    token = bot_token()
    if not token:
        return
    import bot

    def connected(username: str) -> None:
        bot_state["name"] = f"@{username}"

    threading.Thread(
        target=bot.run,
        kwargs={"token": token, "kiosk_url": f"http://127.0.0.1:{port}", "on_connected": connected},
        name="telegram-bot",
        daemon=True,
    ).start()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--open", action="store_true", help="open the kiosk screen in the default browser")
    args = ap.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    url = f"http://localhost:{args.port}"

    if kiosk_already_running(args.port):  # started twice: just show the one that is running
        print(f"Kiosk allaqachon ishlayapti: {url}", flush=True)
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{args.port}/api/status", timeout=2) as res:
                running_bot = json.load(res).get("bot", "")
        except Exception:  # noqa: BLE001
            running_bot = ""
        if running_bot:
            print(f"Bot ham ishlayapti: {running_bot}", flush=True)
        elif bot_token():
            print("Bot yoqilmagan. Ishlayotgan kiosk oynasini yoping va shu faylni qayta oching.", flush=True)
        if args.open:
            webbrowser.open(url)
        return

    if args.open:
        threading.Timer(1.5, webbrowser.open, args=(url,)).start()
    print(f"Kiosk: {url}", flush=True)
    print("Model yuklanmoqda, 15 soniyacha kuting...", flush=True)
    start_bot(args.port)

    # The ordinary port serves this computer only. With oyna_ulanish.json a second port is
    # opened for the public address; app/door.py guards it with the access key.
    config = uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning")
    listeners = [config.bind_socket()]
    public = door.settings()
    if public:
        try:
            listeners.append(door.open_door(public, say=lambda line: print(line, flush=True)))
        except OSError as exc:
            print(f"Tashqi manzil ochilmadi ({exc}). Kiosk faqat shu kompyuterda ishlaydi.", flush=True)
    uvicorn.Server(config).run(sockets=listeners)


if __name__ == "__main__":
    main()
