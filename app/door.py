"""The kiosk's door to the internet (https://oyna.dilmuss.uz).

Normally the kiosk answers only on this computer. When oyna_ulanish.json exists it also opens
a second port - the door - and keeps an SSH connection to the company's web server, which
passes the public address to that port (the server's side is in deploy/oyna-tunnel).

Everything that comes in through the door must show the access key: typed once per device on
the /kirish page, then remembered in a cookie for a year. The key is in oyna_kalit.txt, made
on the first start; delete that file and restart to get a new key and lock every device out.
Requests on the ordinary port - this computer's own screen and the Telegram bot - are never
asked for it.

oyna_ulanish.json (not in git):
    {"address": "https://oyna.dilmuss.uz", "server": "<the web server's address>", "ssh_port": 2222,
     "user": "tunnel", "key_file": "~/.ssh/dilmuss_oyna_tunnel",
     "known_hosts": "~/.ssh/dilmuss_oyna_known_hosts", "remote_port": 8100, "door_port": 8001}
"""

import hashlib
import hmac
import html
import json
import os
import secrets
import shutil
import socket
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse

ROOT = Path(__file__).resolve().parent.parent
SETTINGS_FILE = ROOT / "oyna_ulanish.json"
KEY_FILE = ROOT / "oyna_kalit.txt"

COOKIE = "oyna_kalit"
COOKIE_SECONDS = 365 * 24 * 60 * 60
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O and 1/I: the key is typed by hand
MAX_WRONG = 8  # wrong keys from one address ...
WRONG_SECONDS = 600  # ... within this long, then that address waits
OPEN_TO_ALL = ("/brand/", "/fonts/")  # what the page that asks for the key is made of

_state = {"port": 0, "token": "", "key": "", "address": "", "connected": False}
_wrong: dict[str, deque] = {}
_lock = threading.Lock()


# ---------- the access key ----------


def normalise(text: str) -> str:
    """The key as typed: case, spaces and dashes do not matter."""
    return "".join(ch for ch in text.upper() if ch.isalnum())


def access_key() -> str:
    try:
        key = normalise(KEY_FILE.read_text(encoding="utf-8"))
        if len(key) >= 8:
            return key
    except OSError:
        pass
    key = "".join(secrets.choice(LETTERS) for _ in range(12))  # 60 bits
    KEY_FILE.write_text("-".join(key[i : i + 4] for i in (0, 4, 8)) + "\n", encoding="utf-8")
    return key


def _token(key: str) -> str:
    """What a device keeps in its cookie: proof that the key was typed, not the key itself."""
    return hmac.new(key.encode(), b"dilmuss-oyna-door-1", hashlib.sha256).hexdigest()


def _waiting(who: str) -> bool:
    now = time.time()
    with _lock:
        tries = _wrong.get(who)
        while tries and now - tries[0] > WRONG_SECONDS:
            tries.popleft()
        if not tries:
            _wrong.pop(who, None)
            return False
        return len(tries) >= MAX_WRONG


def _note_wrong(who: str) -> None:
    with _lock:
        if len(_wrong) > 5000:  # never let strangers fill the memory
            _wrong.clear()
        _wrong.setdefault(who, deque()).append(time.time())


# ---------- the page that asks for the key ----------

PAGE = """<!doctype html>
<html lang="uz">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>DILMUSS oyna</title>
<link rel="icon" href="/brand/favicon-32x32.png">
<style>
@font-face { font-family: "Instrument Sans"; src: url("/fonts/InstrumentSans-400.woff2") format("woff2"); font-weight: 400; font-display: swap; }
@font-face { font-family: "Instrument Sans"; src: url("/fonts/InstrumentSans-600.woff2") format("woff2"); font-weight: 600; font-display: swap; }
:root { --backdrop: #1d060c; --wall: #4d1526; --pink: #d86487; --pink-pressed: #c2507a; --text: #fff6f9; --quiet: #d9b5c1; }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100dvh; display: grid; place-items: center; padding: 1.5rem;
  font-family: "Instrument Sans", system-ui, sans-serif; color: var(--text);
  background: radial-gradient(95% 75% at 15% 5%, var(--wall) 0%, transparent 62%), var(--backdrop); }
main { width: min(100%, 24rem); }
img { display: block; height: 2rem; width: auto; margin-bottom: 2.75rem; }
h1 { margin: 0 0 0.5rem; font-size: 1.75rem; font-weight: 600; letter-spacing: -0.01em; }
p { margin: 0 0 1.5rem; line-height: 1.5; color: var(--quiet); }
label { display: block; margin-bottom: 0.4rem; font-size: 0.9rem; color: var(--quiet); }
input { width: 100%; padding: 0.85rem 1rem; border: 1px solid rgba(255, 255, 255, 0.3); border-radius: 0.75rem;
  background: rgba(255, 255, 255, 0.08); color: var(--text); font: inherit; font-size: 1.25rem; letter-spacing: 0.08em; }
input:focus-visible { outline: 2px solid var(--pink); outline-offset: 2px; }
button { width: 100%; min-height: 3.5rem; margin-top: 1rem; border: 0; border-radius: 999px; background: var(--pink);
  color: #fff; font: inherit; font-size: 1.15rem; font-weight: 600; cursor: pointer; }
button:active { background: var(--pink-pressed); }
button:focus-visible { outline: 2px solid #fff; outline-offset: 2px; }
.problem { margin: 1rem 0 0; color: #ffd0dc; }
</style>
</head>
<body>
<main>
<img src="/brand/dilmuss-logo-white.svg" alt="DILMUSS" width="180" height="33">
<h1>Kirish kaliti</h1>
<p>Bu ekran DILMUSS do\u2018konlari uchun. Kalitni bir marta kiriting, shu qurilma uni eslab qoladi.</p>
<form method="post" action="/kirish">
<label for="kalit">Kalit</label>
<input id="kalit" name="kalit" type="text" required autofocus autocomplete="off" autocapitalize="characters" spellcheck="false">
<button type="submit">Kirish</button>
</form>
__PROBLEM__
</main>
</body>
</html>
"""

PROBLEMS = {
    "wrong": "Kalit noto\u2018g\u2018ri. Qayta urinib ko\u2018ring.",
    "wait": "Juda ko\u2018p noto\u2018g\u2018ri urinish. 10 daqiqadan keyin qayta urinib ko\u2018ring.",
}


def _page(problem: str = "", status: int = 200) -> HTMLResponse:
    line = f'<p class="problem" role="alert">{html.escape(PROBLEMS[problem])}</p>' if problem else ""
    return HTMLResponse(PAGE.replace("__PROBLEM__", line), status, headers={"Cache-Control": "no-store"})


# ---------- the door itself ----------


class Door:
    """Lets every request on the ordinary port through, and asks requests that came in through
    the door's port for the key. Which port a request came in on cannot be faked from outside."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        port = _state["port"]
        if scope["type"] != "http" or not port or (scope.get("server") or ("", 0))[1] != port:
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        path = scope["path"]
        shown = request.cookies.get(COOKIE, "").encode("utf-8", "replace")
        has_key = hmac.compare_digest(shown, _state["token"].encode())

        if path == "/kirish":
            response = await self._ask(request, has_key)
        elif path == "/robots.txt":
            response = PlainTextResponse("User-agent: *\nDisallow: /\n")
        elif has_key or path.startswith(OPEN_TO_ALL):
            await self.app(scope, receive, send)
            return
        elif path.startswith(("/api/", "/garments/")):
            response = JSONResponse({"detail": "access key needed"}, 401, headers={"Cache-Control": "no-store"})
        else:
            response = RedirectResponse("/kirish", 303)
        await response(scope, receive, send)

    async def _ask(self, request: Request, has_key: bool):
        if has_key:
            return RedirectResponse("/", 303)
        if request.method != "POST":
            return _page()
        who = request.client.host if request.client else "?"
        if _waiting(who):
            return _page("wait", 429)
        try:
            if int(request.headers.get("content-length", "0")) > 2048:
                return _page("wrong", 413)
        except ValueError:
            return _page("wrong", 400)
        typed = parse_qs((await request.body()).decode("utf-8", "replace")).get("kalit", [""])[0]
        if not hmac.compare_digest(normalise(typed).encode(), _state["key"].encode()):
            _note_wrong(who)
            return _page("wrong", 401)
        response = RedirectResponse("/", 303)
        response.set_cookie(COOKIE, _state["token"], max_age=COOKIE_SECONDS, httponly=True, secure=True, samesite="lax")
        return response


# ---------- the connection to the web server ----------

_job = None  # Windows: see _end_with_this_program


def _end_with_this_program(proc: subprocess.Popen) -> None:
    """Windows: put the ssh process in a job that is closed - and ssh ended - when this program
    ends, however it ends. Without it a closed window leaves ssh behind, still holding the
    server's port, and the next start cannot connect."""
    global _job
    if os.name != "nt":
        return
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    if _job is None:
        _job = kernel.CreateJobObjectW(None, None)
        limits = Extended()
        limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        kernel.SetInformationJobObject(_job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    kernel.AssignProcessToJobObject(_job, int(proc._handle))


def _path(text: str) -> str:
    return str(Path(text).expanduser()).replace("\\", "/")


def _ssh_command(cfg: dict) -> list[str]:
    ssh = shutil.which("ssh") or "ssh"
    return [
        ssh, "-N", "-T",
        "-o", "BatchMode=yes",
        "-o", "IdentitiesOnly=yes",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "StrictHostKeyChecking=yes",
        # quoted for ssh itself: it would read a path with a space in it as two files
        "-o", f'UserKnownHostsFile="{_path(cfg["known_hosts"])}"',
        "-o", "ServerAliveInterval=20",
        "-o", "ServerAliveCountMax=3",
        "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
        "-i", _path(cfg["key_file"]),
        "-p", str(cfg.get("ssh_port", 2222)),
        "-R", f"0.0.0.0:{cfg.get('remote_port', 8100)}:127.0.0.1:{cfg['door_port']}",
        f"{cfg.get('user', 'tunnel')}@{cfg['server']}",
    ]  # fmt: skip


def _keep_connected(cfg: dict, say: Callable[[str], None]) -> None:
    """Runs for as long as the program does: holds the connection and remakes it when it drops."""
    command = _ssh_command(cfg)
    pause, told_down = 5, False
    while True:
        started = time.time()
        try:
            proc = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            say(f"Tashqi manzil: ssh dasturi ishga tushmadi ({exc}). Kiosk faqat shu kompyuterda ishlaydi.")
            return
        _end_with_this_program(proc)
        try:
            proc.wait(timeout=6)  # a refused connection or a taken port ends it within seconds
        except subprocess.TimeoutExpired:
            _state["connected"] = True
            say(f"Tashqi manzil ulandi: {cfg['address']}")
            told_down = False
            proc.wait()
        _state["connected"] = False
        why = (proc.stderr.read() or "").strip().splitlines()[-1:] or ["sabab ko\u02bbrsatilmadi"]
        if not told_down:
            say(f"Tashqi manzil uzildi ({why[0]}). Qayta ulanmoqda\u2026")
            told_down = True
        if time.time() - started > 120:
            pause = 5
        time.sleep(pause)
        pause = min(pause * 2, 60)


# ---------- what server.py uses ----------


def settings() -> Optional[dict]:
    """The connection settings, or None when this computer has no door to the internet."""
    try:
        cfg = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        print("oyna_ulanish.json o\u02bbqilmadi: tashqi manzil ochilmaydi.", flush=True)
        return None
    missing = [name for name in ("address", "server", "key_file", "known_hosts", "door_port") if not cfg.get(name)]
    if missing:
        print(f"oyna_ulanish.json da yetishmaydi: {', '.join(missing)}. Tashqi manzil ochilmaydi.", flush=True)
        return None
    return cfg


def open_door(cfg: dict, say: Callable[[str], None]) -> socket.socket:
    """Open the door's port (for the ssh connection on this computer only) and start keeping
    the connection to the web server. Returns the listening socket for the web server to serve."""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", int(cfg["door_port"])))
    listener.set_inheritable(True)
    key = access_key()
    _state.update(port=int(cfg["door_port"]), key=key, token=_token(key), address=cfg["address"])
    say(f"Tashqi manzil: {cfg['address']} (kirish kaliti {KEY_FILE.name} faylida)")
    threading.Thread(target=_keep_connected, args=(cfg, say), name="door-tunnel", daemon=True).start()
    return listener


def status() -> dict:
    """For /api/status: is there a public address, and is it connected right now."""
    return {"address": _state["address"], "connected": _state["connected"]} if _state["port"] else {}
