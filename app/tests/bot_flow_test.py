"""End-to-end test of the Telegram bot without Telegram.

A small stand-in for Telegram's Bot API runs on this computer; the real bot (app/bot.py) is
pointed at it and at the running kiosk, so everything from "the customer taps a button" to
"the try-on picture is sent" is exercised, graphics card included. What it cannot show is how
the real Telegram behaves - that needs the owner's bot key.

It plays these customers:
    1  picks a dress, sends a full-length photo, then a top on the same photo, then hits the
       daily limit
    2  sends photos that must be turned away (selfie, cut at the knees, lying on its side,
       tiny, not a picture)
    3 and 4  send photos at the same moment, so one of them waits in the queue
    5  sends a photo before picking anything
plus a group chat and a message from long ago, which must be ignored.

Usage (the kiosk must be running):
    python app/tests/bot_flow_test.py <folder with person photos> <output folder> [--kiosk URL]
Prints one line per step and exits 1 on the first failure.
"""

import argparse
import asyncio
import io
import queue
import socket
import sys
import threading
import time
from pathlib import Path

import requests
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageOps

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # python -I does not look next to the script
import bot as bot_module  # noqa: E402

TOKEN = "0:stand-in"  # deliberately not shaped like a real key; only the stand-in accepts it


class FakeTelegram:
    """Answers the Bot API calls the bot makes, and remembers them."""

    def __init__(self) -> None:
        self.updates: queue.Queue = queue.Queue()
        self.calls: list[dict] = []  # {"method", plain parameters..., "file": bytes or None}
        self.files: dict[str, bytes] = {}
        self.poll_timeouts: list[str] = []
        self.lock = threading.Lock()
        self._id = 100
        self.app = FastAPI()
        self.app.post("/bot{token}/{method}")(self.api)
        self.app.get("/file/bot{token}/{path:path}")(self.file)

    def new_id(self) -> int:
        with self.lock:
            self._id += 1
            return self._id

    async def api(self, token: str, method: str, request: Request):
        if token != TOKEN:
            return JSONResponse({"ok": False, "error_code": 401, "description": "Unauthorized"}, 401)
        form = await request.form()
        call: dict = {"method": method, "file": None}
        for key, value in form.items():
            if hasattr(value, "read"):
                call["file"] = await value.read()
            else:
                call[key] = value

        if method == "getUpdates":
            self.poll_timeouts.append(str(call.get("timeout", "")))
            try:  # hold the request open like Telegram does, but only briefly
                first = await asyncio.to_thread(self.updates.get, True, 0.5)
            except queue.Empty:
                return {"ok": True, "result": []}
            return {"ok": True, "result": [first]}

        self.calls.append(call)
        if method == "getMe":
            return {"ok": True, "result": {"id": 42, "is_bot": True, "first_name": "DILMUSS", "username": "dilmuss_sinov_bot"}}
        if method == "getFile":
            data = self.files.get(str(call.get("file_id")))
            if data is None:
                return JSONResponse({"ok": False, "error_code": 400, "description": "Bad Request: file not found"}, 400)
            return {"ok": True, "result": {"file_id": call["file_id"], "file_size": len(data), "file_path": f"photos/{call['file_id']}"}}
        if method in ("sendMessage", "sendPhoto"):
            message = {"message_id": self.new_id(), "date": int(time.time()), "chat": {"id": int(call["chat_id"]), "type": "private"}}
            if method == "sendPhoto":
                file_id = str(call.get("photo") or f"sent-{message['message_id']}")
                if call["file"] is not None:
                    self.files[file_id] = call["file"]
                message["photo"] = [{"file_id": f"{file_id}-small"}, {"file_id": file_id}]
            else:
                message["text"] = call.get("text", "")
            return {"ok": True, "result": message}
        return {"ok": True, "result": True}

    async def file(self, token: str, path: str):
        data = self.files.get(path.removeprefix("photos/"))
        return Response(data, media_type="application/octet-stream") if data is not None else Response(status_code=404)

    # ---------- what customers do ----------

    def _push(self, body: dict) -> None:
        self.updates.put({"update_id": self.new_id(), **body})

    def says(self, chat: int, text: str, chat_type: str = "private", age: int = 0) -> None:
        self._push({"message": {"message_id": self.new_id(), "date": int(time.time()) - age, "chat": {"id": chat, "type": chat_type}, "text": text}})

    def taps(self, chat: int, data: str) -> None:
        self._push({"callback_query": {"id": str(self.new_id()), "data": data, "message": {"message_id": 1, "date": int(time.time()), "chat": {"id": chat, "type": "private"}}}})

    def sends_photo(self, chat: int, data: bytes, as_file: str = "") -> None:
        file_id = f"from-customer-{self.new_id()}"
        self.files[file_id] = data
        message = {"message_id": self.new_id(), "date": int(time.time()), "chat": {"id": chat, "type": "private"}}
        if as_file:
            message["document"] = {"file_id": file_id, "mime_type": as_file}
        else:
            message["photo"] = [{"file_id": f"{file_id}-small"}, {"file_id": file_id}]
        self._push({"message": message})

    def sent_to(self, chat: int, method: str = "") -> list[dict]:
        return [c for c in list(self.calls) if str(c.get("chat_id")) == str(chat) and (not method or c["method"] == method)]


def jpeg(img: Image.Image) -> bytes:
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("people", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--kiosk", default="http://127.0.0.1:8000")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    status = requests.get(f"{args.kiosk}/api/status", timeout=5).json()
    if status.get("model") != "ready":
        print("the kiosk is not ready:", status)
        return 1
    catalog = requests.get(f"{args.kiosk}/api/catalog", timeout=5).json()
    tops = [i for i in catalog if i["group"] == "top"]
    dresses = [i for i in catalog if i["group"] == "dress"]
    if not tops or not dresses:
        print("this test needs a top and a dress in the catalogue")
        return 1

    photos = sorted(args.people.glob("*.jpg"))
    whole_a = ImageOps.exif_transpose(Image.open(photos[0])).convert("RGB")
    whole_b = ImageOps.exif_transpose(Image.open(photos[-1])).convert("RGB")

    fake = FakeTelegram()
    with socket.socket() as probe:  # any free port, never a fixed one
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(fake.app, host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)

    said: list[str] = []
    about = "Manzil: sinov uchun yozilgan qator"
    the_bot = bot_module.Bot(
        TOKEN,
        args.kiosk,
        api_base=f"http://127.0.0.1:{port}",
        settings={"kunlik_limit": 2, "dokon_haqida": about},
        say=said.append,
    )
    runner = threading.Thread(target=the_bot.run, daemon=True)
    runner.start()

    def wait(what: str, check, seconds: float = 20):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            found = check()
            if found:
                return found
            time.sleep(0.2)
        raise AssertionError(f"timed out waiting for: {what}")

    def expect(condition: bool, what: str) -> None:
        if not condition:
            raise AssertionError(what)

    def text_to(chat: int, part: str, seconds: float = 20) -> dict:
        return wait(f"a message with '{part}' to chat {chat}", lambda: next((c for c in fake.sent_to(chat, "sendMessage") if part in c.get("text", "")), None), seconds)

    def result_to(chat: int, count: int, seconds: float) -> dict:
        got = wait(
            f"result picture {count} to chat {chat}",
            lambda: (lambda r: r[count - 1] if len(r) >= count else None)([c for c in fake.sent_to(chat, "sendPhoto") if "taxminiy" in c.get("caption", "")]),
            seconds,
        )
        expect(got["file"] is not None and Image.open(io.BytesIO(got["file"])).size[0] > 300, "the result is not a picture")
        return got

    try:
        wait("the bot to connect", lambda: any("Bot ishlayapti" in line for line in said))
        print("CONNECTED", said[-1])

        # ---- customer 1: dress, then a top on the same photo, then the daily limit ----
        fake.says(1, "/start")
        hello = text_to(1, "Assalomu alaykum")
        expect("g:top" in hello["reply_markup"] and "g:dress" in hello["reply_markup"], "no group buttons under the greeting")
        print("START ok: greeting with both groups")

        fake.taps(1, "g:dress")
        cards = wait("the dress cards", lambda: (lambda c: c if len(c) >= min(len(dresses), bot_module.PAGE) else None)(fake.sent_to(1, "sendPhoto")))
        expect(all("soʻm" in c["caption"] and '"p:' in c["reply_markup"] for c in cards), "a card lacks its price or button")
        (args.out / "card.jpg").write_bytes(cards[0]["file"])
        print(f"CARDS ok: {len(cards)} dresses, first caption: {cards[0]['caption']!r}")

        fake.taps(1, f"p:{dresses[0]['id']}")
        text_to(1, "boshingizdan oyogʻingizgacha")
        fake.sends_photo(1, jpeg(whole_a))
        started = time.monotonic()
        text_to(1, "Kiydiryapmiz")
        dress = result_to(1, 1, 150)
        (args.out / "result_dress.jpg").write_bytes(dress["file"])
        expect(dresses[0]["name"] in dress["caption"] and about in dress["caption"], "the result caption lacks the name or the shop line")
        wait("the 'working' line to be removed", lambda: fake.sent_to(1, "deleteMessage"))
        print(f"DRESS ok: {time.monotonic() - started:.0f} s, caption: {dress['caption']!r}")

        fake.taps(1, "menu")
        wait("the menu again", lambda: len([c for c in fake.sent_to(1, "sendMessage") if "g:top" in c.get("reply_markup", "")]) >= 2)
        fake.taps(1, f"p:{tops[0]['id']}")
        again = text_to(1, "yelkangiz va qoʻllaringiz")
        expect('"use"' in again.get("reply_markup", ""), "the last photo is not offered")
        fake.taps(1, "use")
        started = time.monotonic()
        top = result_to(1, 2, 150)
        (args.out / "result_top.jpg").write_bytes(top["file"])
        print(f"TOP_ON_SAME_PHOTO ok: {time.monotonic() - started:.0f} s")

        fake.taps(1, f"p:{tops[-1]['id']}")
        wait("the photo request", lambda: len([c for c in fake.sent_to(1, "sendMessage") if "yelkangiz va qoʻllaringiz" in c.get("text", "")]) >= 2)
        fake.taps(1, "use")
        text_to(1, "bir kunlik chegara")
        print("LIMIT ok: the third try-on of the day is refused")

        # ---- customer 2: photos that must be turned away, none of which may reach the queue ----
        selfie = whole_a.crop((0, 0, whole_a.width, int(whole_a.height * 0.35)))
        tall_selfie = ImageOps.pad(selfie, (720, 960), color="white", centering=(0.5, 0.0))
        knees = whole_a.crop((0, 0, whole_a.width, int(whole_a.height * 0.75)))
        bad = [
            (tops[0], jpeg(tall_selfie), "", "selfi yaramaydi", "selfie"),
            (dresses[0], jpeg(knees), "", "boshdan oyoqqacha", "cut at the knees, for a dress"),
            (tops[0], jpeg(whole_a.rotate(90, expand=True)), "", "yotiq tushgan", "lying on its side"),
            (tops[0], jpeg(whole_a.resize((180, 320))), "", "juda kichik", "tiny"),
            (tops[0], b"this is not a picture", "image/jpeg", "surat sifatida ochib", "not a picture"),
        ]
        for item, data, as_file, reply, name in bad:
            before = len(fake.sent_to(2, "sendMessage"))
            fake.taps(2, f"p:{item['id']}")
            wait("the photo request", lambda: len(fake.sent_to(2, "sendMessage")) > before)
            fake.sends_photo(2, data, as_file)
            text_to(2, reply, 40)
            print(f"REFUSED ok: {name}")
        time.sleep(1)
        expect(not [c for c in fake.sent_to(2, "sendPhoto") if "taxminiy" in c.get("caption", "")], "a refused photo was tried on")
        waiting = requests.get(f"{args.kiosk}/api/status", timeout=5).json()
        expect(waiting.get("waiting", 0) == 0, f"a refused photo reached the queue: {waiting}")

        # A good photo cut at the hips is enough for a top.
        hips = whole_b.crop((0, 0, whole_b.width, int(whole_b.height * 0.56)))
        answer = requests.post(f"{args.kiosk}/api/photo_check", files={"photo": ("p.jpg", jpeg(hips), "image/jpeg")}, data={"group": "top"}, timeout=30).json()
        expect(answer == {"problem": ""}, f"a hips-up photo was refused for a top: {answer}")
        print("HIPS_UP_FOR_TOP ok: accepted")

        # ---- customers 3 and 4 at the same moment: one of them waits ----
        fake.taps(3, f"p:{tops[0]['id']}")
        fake.taps(4, f"p:{dresses[-1]['id']}")
        text_to(3, "tanlandi")
        text_to(4, "tanlandi")
        fake.sends_photo(3, jpeg(whole_b))
        fake.sends_photo(4, jpeg(whole_b))
        queued = wait(
            "a 'you are in the queue' line",
            lambda: next((c for c in fake.calls if c["method"] == "editMessageText" and "Navbatdasiz" in c.get("text", "")), None),
            60,
        )
        print(f"QUEUE ok: chat {queued['chat_id']} was told: {queued['text']!r}")
        third, fourth = result_to(3, 1, 200), result_to(4, 1, 200)
        (args.out / "result_queue_top.jpg").write_bytes(third["file"])
        (args.out / "result_queue_dress.jpg").write_bytes(fourth["file"])
        print("BOTH_SERVED ok")

        # ---- customer 5: photo first ----
        fake.sends_photo(5, jpeg(whole_b))
        first = text_to(5, "Surat qabul qilindi")
        expect("g:top" in first["reply_markup"], "no groups offered after a photo")
        print("PHOTO_FIRST ok")

        # ---- ignored: a group chat, and a message that waited an hour ----
        fake.says(-100, "/start", chat_type="group")
        fake.says(6, "/start", age=3600)
        fake.says(7, "salom")
        text_to(7, "Kiyimni tanlang")  # sent after the two above, so they have been handled
        expect(not fake.sent_to(-100) and not fake.sent_to(6), "an ignored chat got an answer")
        print("IGNORED ok: group chat and stale message")

        # ---- housekeeping ----
        wait("all four try-ons to be logged", lambda: sum("yuborildi" in line for line in said) >= 4)
        expect(fake.poll_timeouts and set(fake.poll_timeouts) == {"25"}, f"getUpdates must long-poll: {set(fake.poll_timeouts)}")
        print(f"LONG_POLL ok: {len(fake.poll_timeouts)} polls, each asked Telegram to hold for 25 s")
        expect(not any(TOKEN in line for line in said), "the key appears in the bot's own log lines")
        left = wait("the kiosk to forget every result", lambda: (lambda s: s if s["results_in_memory"] == 0 else None)(requests.get(f"{args.kiosk}/api/status", timeout=5).json()))
        print(f"FORGOTTEN ok: results left in the kiosk's memory: {left['results_in_memory']}")
        print("BOT_LOG")
        for line in said:
            print("  ", line)
        print("PASSED")
        return 0
    except AssertionError as problem:
        print("FAILED:", problem)
        print("BOT_LOG", *said, sep="\n   ")
        print("LAST_CALLS", *[{k: (v if k != "file" else (len(v) if v else None)) for k, v in c.items()} for c in fake.calls[-8:]], sep="\n   ")
        return 1
    finally:
        the_bot.stop.set()
        server.should_exit = True


if __name__ == "__main__":
    sys.exit(main())
