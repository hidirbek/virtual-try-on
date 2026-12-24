"""DILMUSS try-on: Telegram bot.

A customer picks a garment in the chat, sends a photo of herself and gets the try-on picture
back. The bot does no image work itself: it hands the photo to the kiosk program on this
computer (app/server.py) through the same local address the kiosk screen uses, so the bot and
the screen share one queue and one graphics card.

It asks Telegram for new messages itself (long polling), so the computer needs internet but
no public address, domain or certificate.

What it keeps, in memory only: which garment a chat picked, Telegram's reference to the last
photo that chat sent (not the picture), and how many try-ons the chat made today. A photo is
fetched from Telegram when it is needed and dropped once the result is sent.

Usage:
    python app/bot.py --setup     ask for the key from @BotFather and save it (first run)
    python app/bot.py             run alone, next to a kiosk that is already running
Normally app/server.py starts the bot by itself when the key has been saved.

Settings (environment variables):
    TRYON_TELEGRAM_API   address of the Bot API, default https://api.telegram.org
                         (app/tests points it at a stand-in on this computer)
"""

import argparse
import hashlib
import html
import io
import json
import os
import re
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Optional

import requests
from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
TOKEN_FILE = ROOT / "bot_token.txt"
SETTINGS_FILE = ROOT / "bot_sozlamalar.json"
DEFAULT_SETTINGS = {
    "kunlik_limit": 10,  # try-ons one person may make in a day
    "dokon_haqida": "",  # a line under every result: address, phone, opening hours
}

TELEGRAM = os.environ.get("TRYON_TELEGRAM_API", "https://api.telegram.org").rstrip("/")
PAGE = 6  # garments shown at a time
PHOTO_KEPT_SECONDS = 60 * 60  # how long "use my last photo" is offered
STALE_SECONDS = 10 * 60  # a message that waited longer than this while the bot was off is skipped
JOB_TIMEOUT_SECONDS = 6 * 60
MIN_SIDE = 400  # pixels; smaller photos come out blurred
FULL_LENGTH_RATIO = 1.25  # a head-to-toe photo is at least this much taller than wide
MAX_PHOTO_BYTES = 10 * 1024 * 1024

TEXT = {
    "hello": (
        "Assalomu alaykum! Bu DILMUSS doʻkonining kiyib koʻrish boti.\n\n"
        "Kiyimni tanlang va oʻz suratingizni yuboring — yarim daqiqada oʻzingizni shu kiyimda koʻrasiz.\n\n"
        "Faqat oʻz suratingizni yuboring. Surat saqlanmaydi."
    ),
    "choose": "Qaysi kiyimni koʻramiz?",
    "group_top": "Ust kiyimlar",
    "group_dress": "Koʻylaklar",
    "pick": "Shuni kiyib koʻrish",
    "more": "Yana {n} ta kiyim bor.",
    "more_button": "Yana koʻrsatish",
    "empty": "Hozircha katalogda kiyim yoʻq. Keyinroq urinib koʻring.",
    "gone": "Bu kiyim hozir katalogda yoʻq. Boshqasini tanlang:",
    "ask_photo_top": (
        "<b>{name}</b> tanlandi.\n\n"
        "Endi oʻz suratingizni yuboring:\n"
        "• tik turgan holda, kadrda yolgʻiz oʻzingiz\n"
        "• yelkangiz va qoʻllaringiz toʻliq koʻrinsin\n"
        "• yorugʻ joyda, telefonni tik ushlab"
    ),
    "ask_photo_dress": (
        "<b>{name}</b> tanlandi.\n\n"
        "Endi oʻz suratingizni yuboring:\n"
        "• boshingizdan oyogʻingizgacha toʻliq koʻrinsin\n"
        "• tik turgan holda, kadrda yolgʻiz oʻzingiz\n"
        "• yorugʻ joyda, telefonni tik ushlab"
    ),
    "use_last": "Oldingi suratim bilan",
    "photo_first": "Surat qabul qilindi. Endi kiyimni tanlang:",
    "working": "Kiydiryapmiz. Yarim daqiqacha kuting.",
    "waiting": "Navbatdasiz: oldingizda {n} ta surat bor. Tayyor boʻlishi bilan yuboraman.",
    "busy": "Oldingi suratingiz hali tayyor emas. Biroz kuting.",
    "note_top": "Bu taxminiy koʻrinish. Oʻlcham va mato haqida sotuvchidan soʻrang.",
    "note_dress": (
        "Bu taxminiy koʻrinish: rangi va uzunligi haqiqiy koʻylakda biroz boshqacha boʻlishi mumkin. "
        "Oʻlcham haqida sotuvchidan soʻrang."
    ),
    "another": "Boshqa kiyimni koʻrish",
    "limit": "Bugun {n} ta kiyimni kiyib koʻrdingiz — bu bir kunlik chegara. Ertaga yana urinib koʻring.",
    "full_queue": "Hozir navbat katta. Bir-ikki daqiqadan keyin suratni qayta yuboring.",
    "not_ready": "Dastur hozir ishga tushyapti. Bir daqiqadan keyin suratni qayta yuboring.",
    "failed": (
        "Kiyimni kiydirib boʻlmadi. Boshqa surat yuborib koʻring: tik turgan holda, "
        "yorugʻ joyda, kadrda yolgʻiz oʻzingiz."
    ),
    "offline": "Dastur javob bermayapti. Keyinroq urinib koʻring.",
    "not_image": "Bu faylni surat sifatida ochib boʻlmadi. Oddiy surat yuboring.",
    "too_big": "Surat juda katta. Uni fayl sifatida emas, oddiy surat sifatida yuboring.",
    "too_small": "Surat juda kichik, kiyim xira chiqadi. Kattaroq surat yuboring.",
    "need_upright": "Bu surat yotiq tushgan. Telefonni tik ushlab, tik turgan holda tushgan surat yuboring.",
    "no_person": "Suratda odam koʻrinmadi. Oʻzingiz tik turgan holda tushgan surat yuboring.",
    "need_torso": (
        "Bu suratda faqat yuz va yelka koʻrinyapti — selfi yaramaydi. "
        "Boshdan songacha yoki toʻliq boʻy bilan tushgan surat yuboring."
    ),
    "need_full": (
        "Koʻylak uchun boshdan oyoqqacha tushgan tik surat kerak. "
        "Telefonni tik ushlab, 2–3 qadam naridan tushgan surat yuboring."
    ),
    "help": "Kiyimni tanlang, keyin oʻz suratingizni yuboring.",
}

GROUPS = ("top", "dress")


class TelegramError(Exception):
    def __init__(self, code: int, description: str) -> None:
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


class Telegram:
    """The few Bot API calls the bot needs. Errors never carry the address, because the
    address contains the bot's key."""

    def __init__(self, token: str, api_base: str = TELEGRAM) -> None:
        self._base = f"{api_base}/bot{token}"
        self._files = f"{api_base}/file/bot{token}"
        self._local = threading.local()

    def _session(self) -> requests.Session:
        if not hasattr(self._local, "session"):
            self._local.session = requests.Session()
        return self._local.session

    def call(self, method: str, files: Optional[dict] = None, wait: float = 30, **params):
        """`wait` is how long this computer waits for Telegram's answer. Every other named
        value goes to Telegram as it is - including `timeout`, which getUpdates needs."""
        data = {
            key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list, bool)) else value
            for key, value in params.items()
            if value is not None
        }
        for _ in range(4):
            try:
                answer = self._session().post(f"{self._base}/{method}", data=data, files=files, timeout=wait)
                body = answer.json()
            except requests.RequestException as exc:
                raise TelegramError(0, f"no connection ({type(exc).__name__})") from None
            except ValueError:
                raise TelegramError(answer.status_code, "unreadable answer") from None
            if body.get("ok"):
                return body["result"]
            if body.get("error_code") == 429:  # too many messages: Telegram says how long to wait
                time.sleep(min(30, body.get("parameters", {}).get("retry_after", 1)) + 0.5)
                continue
            raise TelegramError(body.get("error_code", answer.status_code), str(body.get("description", "")))
        raise TelegramError(429, "still too many requests")

    def download(self, file_id: str) -> bytes:
        info = self.call("getFile", file_id=file_id)
        if info.get("file_size", 0) > MAX_PHOTO_BYTES:
            raise TelegramError(413, "file too big")
        try:
            answer = self._session().get(f"{self._files}/{info['file_path']}", timeout=60)
        except requests.RequestException as exc:
            raise TelegramError(0, f"no connection ({type(exc).__name__})") from None
        if answer.status_code != 200:
            raise TelegramError(answer.status_code, "file not available")
        return answer.content


@dataclass
class Chat:
    picked: Optional[int] = None  # the garment this chat wants to try
    photo: str = ""  # Telegram's reference to the last photo; the picture itself is not kept
    photo_at: float = 0.0
    busy: bool = False  # a try-on is running for this chat
    used: int = 0  # try-ons today
    day: Optional[date] = None
    seen: float = 0.0


def som(amount: int) -> str:
    return f"{amount:,}".replace(",", " ") + " soʻm"


def garment_caption(item: dict) -> str:
    lines = [f"<b>{html.escape(item['name'])}</b>"]
    old = item.get("old_price")
    if old and old > item["price"]:
        lines.append(f"<s>{som(old)}</s>  −{round(100 * (1 - item['price'] / old))}%")
    lines.append(f"<b>{som(item['price'])}</b>")
    lines.append(html.escape(str(item["code"])))
    return "\n".join(lines)


def garment_card(data: bytes) -> bytes:
    """The catalogue picture on a white 4:5 card with a margin, so every garment arrives in
    the chat at the same shape instead of whatever shape its file happens to have."""
    img = Image.open(io.BytesIO(data)).convert("RGBA")
    height = max(img.height / 0.86, img.width / 0.86 * 1.25)
    card = Image.new("RGB", (round(height * 0.8), round(height)), "white")
    card.paste(img, ((card.width - img.width) // 2, (card.height - img.height) // 2), img)
    if card.height > 1350:
        card.thumbnail((1080, 1350), Image.LANCZOS)
    out = io.BytesIO()
    card.save(out, "JPEG", quality=90)
    return out.getvalue()


def check_photo(data: bytes, group: str) -> str:
    """Why a photo cannot be used ("" if it can), judged by its size and shape alone. Whether
    a person stands in it the right way is the kiosk's question: see Bot.pose_problem."""
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        img.load()
    except Exception:  # noqa: BLE001 - whatever is wrong with it, it is not a usable picture
        return "not_image"
    width, height = img.size
    if min(width, height) < MIN_SIDE:
        return "too_small"
    if width > height:
        return "need_full" if group == "dress" else "need_upright"
    if group == "dress" and height / width < FULL_LENGTH_RATIO:
        return "need_full"
    return ""


class Bot:
    def __init__(
        self,
        token: str,
        kiosk_url: str,
        api_base: str = TELEGRAM,
        settings: Optional[dict] = None,
        on_connected: Optional[Callable[[str], None]] = None,
        say: Callable[[str], None] = lambda line: print(line, flush=True),
    ) -> None:
        self.tg = Telegram(token, api_base)
        self.kiosk_url = kiosk_url.rstrip("/")
        self._fixed_settings = settings
        self.on_connected = on_connected
        self.say = say
        self.chats: dict[int, Chat] = {}
        self.lock = threading.Lock()
        self.card_ids: dict[str, str] = {}  # garment picture -> Telegram's reference, to send it once only
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="bot")
        self.stop = threading.Event()

    # ---------- settings and catalogue ----------

    def settings(self) -> dict:
        if self._fixed_settings is not None:
            return {**DEFAULT_SETTINGS, **self._fixed_settings}
        try:
            return {**DEFAULT_SETTINGS, **json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))}
        except (OSError, ValueError):
            return dict(DEFAULT_SETTINGS)

    def kiosk(self, method: str, path: str, **kwargs) -> requests.Response:
        return requests.request(method, f"{self.kiosk_url}{path}", timeout=kwargs.pop("timeout", 20), **kwargs)

    def catalog(self) -> list[dict]:
        answer = self.kiosk("GET", "/api/catalog")
        answer.raise_for_status()
        return answer.json()

    def chat(self, chat_id: int) -> Chat:
        with self.lock:
            state = self.chats.setdefault(chat_id, Chat())
            if state.day != date.today():
                state.day, state.used = date.today(), 0
            state.seen = time.time()
            return state

    def has_recent_photo(self, state: Chat) -> bool:
        return bool(state.photo) and time.time() - state.photo_at < PHOTO_KEPT_SECONDS

    # ---------- sending ----------

    def send(self, chat_id: int, text: str, buttons: Optional[list] = None) -> Optional[dict]:
        try:
            return self.tg.call(
                "sendMessage",
                chat_id=chat_id,
                text=text,
                parse_mode="HTML",
                reply_markup={"inline_keyboard": buttons} if buttons else None,
            )
        except TelegramError as exc:
            if exc.code != 403:  # 403: the person blocked the bot
                self.say(f"Bot: xabar yuborilmadi ({exc})")
            return None

    def group_buttons(self, items: list[dict]) -> list:
        row = [
            {"text": TEXT[f"group_{group}"], "callback_data": f"g:{group}"}
            for group in GROUPS
            if any(i["group"] == group for i in items)
        ]
        return [row] if row else []

    def show_menu(self, chat_id: int, text: str) -> None:
        try:
            items = self.catalog()
        except requests.RequestException:
            self.send(chat_id, TEXT["offline"])
            return
        buttons = self.group_buttons(items)
        if not buttons:
            self.send(chat_id, TEXT["empty"])
        elif len(buttons[0]) == 1:  # one kind of garment: nothing to choose between
            self.send(chat_id, text)
            self.show_garments(chat_id, items[0]["group"], 0)
        else:
            self.send(chat_id, text, buttons)

    def show_garments(self, chat_id: int, group: str, start: int) -> None:
        try:
            items = [i for i in self.catalog() if i["group"] == group]
            page = items[start : start + PAGE]
            if not page:
                self.send(chat_id, TEXT["empty"])
                return
            for item in page:
                picture = self.kiosk("GET", item["image"])
                picture.raise_for_status()
                key = hashlib.sha1(picture.content).hexdigest()
                known = self.card_ids.get(key)
                sent = self.tg.call(
                    "sendPhoto",
                    chat_id=chat_id,
                    photo=known,
                    files=None if known else {"photo": ("kiyim.jpg", garment_card(picture.content), "image/jpeg")},
                    caption=garment_caption(item),
                    parse_mode="HTML",
                    reply_markup={"inline_keyboard": [[{"text": TEXT["pick"], "callback_data": f"p:{item['id']}"}]]},
                )
                self.card_ids[key] = sent["photo"][-1]["file_id"]
            left = len(items) - start - len(page)
            if left > 0:
                self.send(
                    chat_id,
                    TEXT["more"].format(n=left),
                    [[{"text": TEXT["more_button"], "callback_data": f"m:{group}:{start + PAGE}"}]],
                )
        except requests.RequestException:
            self.send(chat_id, TEXT["offline"])
        except TelegramError as exc:
            if exc.code != 403:
                self.say(f"Bot: kiyimlar yuborilmadi ({exc})")

    # ---------- what a customer does ----------

    def on_pick(self, chat_id: int, garment_id: int) -> None:
        try:
            item = next((i for i in self.catalog() if i["id"] == garment_id), None)
        except requests.RequestException:
            self.send(chat_id, TEXT["offline"])
            return
        if item is None:
            self.show_menu(chat_id, TEXT["gone"])
            return
        state = self.chat(chat_id)
        state.picked = garment_id
        buttons = [[{"text": TEXT["use_last"], "callback_data": "use"}]] if self.has_recent_photo(state) else None
        self.send(chat_id, TEXT[f"ask_photo_{item['group']}"].format(name=html.escape(item["name"])), buttons)

    def on_photo(self, chat_id: int, file_id: str) -> None:
        state = self.chat(chat_id)
        if state.busy:
            self.send(chat_id, TEXT["busy"])
            return
        state.photo, state.photo_at = file_id, time.time()
        if state.picked is None:
            self.show_menu(chat_id, TEXT["photo_first"])
        else:
            self.start_try_on(chat_id)

    def start_try_on(self, chat_id: int) -> None:
        state = self.chat(chat_id)
        limit = int(self.settings()["kunlik_limit"])
        with self.lock:
            if state.busy:
                reply = TEXT["busy"]
            elif state.picked is None or not self.has_recent_photo(state):
                reply = TEXT["help"]
            elif state.used >= limit:
                reply = TEXT["limit"].format(n=limit)
            else:
                reply = ""
                state.busy = True
        if reply:
            self.send(chat_id, reply)
        else:
            self.pool.submit(self.try_on, chat_id, state, state.picked, state.photo)

    def try_on(self, chat_id: int, state: Chat, garment_id: int, file_id: str) -> None:
        """Runs on its own thread: fetch the photo, queue it at the kiosk, wait, send the result."""
        session = f"tg-{uuid.uuid4().hex}"
        status_message = None
        started = time.monotonic()
        outcome = "xato"
        try:
            item = next((i for i in self.catalog() if i["id"] == garment_id), None)
            if item is None:
                state.picked = None
                self.show_menu(chat_id, TEXT["gone"])
                return

            try:
                photo = self.tg.download(file_id)
            except TelegramError as exc:
                self.send(chat_id, TEXT["too_big" if exc.code == 413 else "not_image"])
                return
            problem = check_photo(photo, item["group"]) or self.pose_problem(photo, item["group"])
            if problem:
                outcome = f"surat yaramadi ({problem})"
                state.photo = ""  # do not offer this one again as "my last photo"
                self.send(chat_id, TEXT[problem])
                return

            status_message = self.send(chat_id, TEXT["working"])
            shown = TEXT["working"]
            queued = self.kiosk(
                "POST",
                "/api/tryon",
                files={"photo": ("photo.jpg", photo, "image/jpeg")},
                data={"garment_id": str(garment_id), "session": session},
                timeout=60,
            )
            if queued.status_code in (429, 503):
                outcome = "navbat toʻla" if queued.status_code == 429 else "dastur tayyor emas"
                self.send(chat_id, TEXT["full_queue" if queued.status_code == 429 else "not_ready"])
                return
            queued.raise_for_status()
            job_id = queued.json()["job_id"]
            with self.lock:
                state.used += 1  # it reached the graphics card's queue, so it counts

            last_action = 0.0
            while True:
                if time.monotonic() - started > JOB_TIMEOUT_SECONDS:
                    raise TimeoutError
                answer = self.kiosk("GET", f"/api/jobs/{job_id}")
                answer.raise_for_status()
                job = answer.json()
                if job["status"] == "done":
                    break
                if job["status"] == "error":
                    outcome = "kiydirilmadi"
                    self.send(chat_id, TEXT["failed"])
                    return
                text = TEXT["waiting"].format(n=job["ahead"]) if job.get("ahead") else TEXT["working"]
                if text != shown and status_message:
                    shown = text
                    self.quietly("editMessageText", chat_id=chat_id, message_id=status_message["message_id"], text=text)
                if time.monotonic() - last_action > 4:  # "sending a photo..." under the bot's name
                    last_action = time.monotonic()
                    self.quietly("sendChatAction", chat_id=chat_id, action="upload_photo")
                time.sleep(1)

            result = self.kiosk("GET", f"/api/jobs/{job_id}/result")
            result.raise_for_status()
            lines = [
                f"<b>{html.escape(item['name'])}</b> — {som(item['price'])}",
                "",
                TEXT[f"note_{item['group']}"],
            ]
            about = str(self.settings().get("dokon_haqida") or "").strip()
            if about:
                lines += ["", html.escape(about)]
            self.tg.call(
                "sendPhoto",
                chat_id=chat_id,
                files={"photo": ("natija.jpg", result.content, "image/jpeg")},
                caption="\n".join(lines),
                parse_mode="HTML",
                reply_markup={"inline_keyboard": [[{"text": TEXT["another"], "callback_data": "menu"}]]},
                wait=90,
            )
            outcome = "yuborildi"
        except (requests.RequestException, TimeoutError):
            self.send(chat_id, TEXT["offline"])
        except TelegramError as exc:
            if exc.code != 403:
                self.say(f"Bot: natija yuborilmadi ({exc})")
        except Exception as exc:  # noqa: BLE001 - one chat's failure must not stop the bot
            self.say(f"Bot: kutilmagan xato ({type(exc).__name__})")
            self.send(chat_id, TEXT["offline"])
        finally:
            state.busy = False
            if status_message:
                self.quietly("deleteMessage", chat_id=chat_id, message_id=status_message["message_id"])
            try:  # the kiosk forgets the result picture now
                self.kiosk("DELETE", f"/api/sessions/{session}")
            except requests.RequestException:
                pass
            self.say(f"Bot {time.strftime('%H:%M')}: kiyim {garment_id} — {outcome}, {time.monotonic() - started:.0f} s")

    def pose_problem(self, photo: bytes, group: str) -> str:
        """Ask the kiosk whether a person stands in the photo the way this garment needs
        (see photo_problem in server.py). If the check itself cannot be made, the photo is let
        through: a wasted half minute is better than turning a good photo away."""
        try:
            answer = self.kiosk(
                "POST",
                "/api/photo_check",
                files={"photo": ("photo.jpg", photo, "image/jpeg")},
                data={"group": group},
                timeout=30,
            )
            problem = answer.json().get("problem", "") if answer.status_code == 200 else ""
        except (requests.RequestException, ValueError):
            return ""
        return problem if problem in ("no_person", "need_torso", "need_full") else ""

    def quietly(self, method: str, **params) -> None:
        try:
            self.tg.call(method, **params)
        except TelegramError:
            pass  # a status line that could not be updated is not worth a message

    # ---------- incoming updates ----------

    def handle(self, update: dict) -> None:
        callback = update.get("callback_query")
        message = update.get("message") or (callback or {}).get("message")
        if not message or message.get("chat", {}).get("type") != "private":
            return  # the bot works in one-to-one chats only
        chat_id = message["chat"]["id"]

        if callback:
            self.quietly("answerCallbackQuery", callback_query_id=callback["id"])
            data = str(callback.get("data", ""))
            if data == "menu":
                self.show_menu(chat_id, TEXT["choose"])
            elif data == "use":
                self.start_try_on(chat_id)
            elif re.fullmatch(r"g:(top|dress)", data):
                self.pool.submit(self.show_garments, chat_id, data[2:], 0)
            elif match := re.fullmatch(r"m:(top|dress):(\d{1,4})", data):
                self.pool.submit(self.show_garments, chat_id, match[1], int(match[2]))
            elif match := re.fullmatch(r"p:(\d{1,9})", data):
                self.on_pick(chat_id, int(match[1]))
            return

        if time.time() - message.get("date", time.time()) > STALE_SECONDS:
            return  # sent while the bot was off, long ago: answering now would only confuse
        if message.get("photo"):
            self.on_photo(chat_id, message["photo"][-1]["file_id"])  # the last one is the largest
        elif str(message.get("document", {}).get("mime_type", "")).startswith("image/"):
            self.on_photo(chat_id, message["document"]["file_id"])
        elif str(message.get("text", "")).split("@")[0].strip() == "/start":
            self.show_menu(chat_id, TEXT["hello"])
        else:
            self.show_menu(chat_id, TEXT["help"])

    def forget_idle_chats(self) -> None:
        cutoff = time.time() - 24 * 60 * 60
        with self.lock:
            for chat_id in [c for c, state in self.chats.items() if state.seen < cutoff and not state.busy]:
                del self.chats[chat_id]

    def run(self) -> None:
        try:
            me = self.tg.call("getMe")
        except TelegramError as exc:
            if exc.code in (401, 404):
                self.say("Bot kaliti notoʻgʻri. bot_token.txt faylini oʻchirib, 'Botni ochish.bat' ni qayta oching.")
            else:
                self.say(f"Bot Telegramga ulana olmadi ({exc}). Internetni tekshirib, dasturni qayta oching.")
            return
        self.quietly("deleteWebhook")
        self.quietly("setMyCommands", commands=[{"command": "start", "description": "Boshlash"}])
        if self.on_connected:
            self.on_connected(me["username"])
        self.say(f"Bot ishlayapti: @{me['username']} — https://t.me/{me['username']}")

        offset = None
        tidied = time.time()
        while not self.stop.is_set():
            try:
                # Long polling: Telegram holds the request open for up to 25 seconds and answers
                # the moment a message arrives. Without `timeout` it would answer at once with
                # nothing, and this loop would ask it again and again without a pause.
                updates = self.tg.call(
                    "getUpdates", wait=40, offset=offset, timeout=25, allowed_updates=["message", "callback_query"]
                )
            except TelegramError as exc:
                if exc.code == 409:  # another copy of this bot is asking Telegram at the same time
                    self.say("Bot boshqa joyda ham ishlayapti. Bittasini yoping.")
                    self.stop.wait(30)
                elif exc.code in (401, 404):
                    self.say("Bot kaliti bekor qilingan. bot_token.txt ni oʻchirib, kalitni qayta kiriting.")
                    return
                else:
                    self.stop.wait(5)  # no internet for a moment: try again
                continue
            for update in updates:
                offset = update["update_id"] + 1
                try:
                    self.handle(update)
                except Exception as exc:  # noqa: BLE001 - one bad message must not stop the bot
                    self.say(f"Bot: xabarni qayta ishlashda xato ({type(exc).__name__})")
            if time.time() - tidied > 60 * 60:
                tidied = time.time()
                self.forget_idle_chats()


def run(token: str, kiosk_url: str, on_connected: Optional[Callable[[str], None]] = None) -> None:
    if not SETTINGS_FILE.exists():  # put the settings where the owner can find and edit them
        try:
            SETTINGS_FILE.write_text(json.dumps(DEFAULT_SETTINGS, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass
    Bot(token, kiosk_url, on_connected=on_connected).run()


def setup() -> int:
    """First run: ask the owner for the key BotFather gave, check it with Telegram, save it."""
    print("Telegram botini ulash")
    print()
    print("1. Telegramda @BotFather ni oching va /newbot deb yozing.")
    print("2. Botga nom bering (masalan: DILMUSS kiyib ko'rish), keyin manzil (oxiri 'bot' bilan tugaydi).")
    print("3. BotFather bergan kalitni nusxalang. U shunga o'xshaydi: 1234567890:AAH...")
    print()
    for _ in range(3):
        try:
            token = input("Kalitni shu yerga qo'ying va Enter bosing: ").strip()
        except EOFError:
            return 1
        if not re.fullmatch(r"\d{6,}:[\w-]{30,}", token):
            print("Bu kalitga o'xshamaydi. BotFather xabaridagi kalitni to'liq nusxalang.")
            continue
        try:
            me = Telegram(token).call("getMe")
        except TelegramError as exc:
            if exc.code in (401, 404):
                print("Telegram bu kalitni tanimadi. Kalitni qayta nusxalab ko'ring.")
            else:
                print(f"Telegramga ulanib bo'lmadi ({exc}). Internetni tekshiring.")
            continue
        TOKEN_FILE.write_text(token + "\n", encoding="utf-8")
        print()
        print(f"Ulandi: @{me['username']}")
        print(f"Mijozlar uchun havola: https://t.me/{me['username']}")
        print("Kalit bot_token.txt faylida saqlandi. Bu faylni hech kimga bermang.")
        return 0
    return 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--setup", action="store_true", help="ask for the bot key and save it")
    ap.add_argument("--kiosk", default="http://127.0.0.1:8000", help="address of the running kiosk program")
    args = ap.parse_args()
    if args.setup:
        return setup()
    try:
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        print("Bot kaliti yo'q. 'Botni ochish.bat' ni oching.")
        return 1
    run(token, args.kiosk)
    return 0


if __name__ == "__main__":
    sys.exit(main())
