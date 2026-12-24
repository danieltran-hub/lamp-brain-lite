"""panel-io: keeps the lamp's settings, and serves the control page on the local network.

  http://<lamp>/   volume, voice, listening, own life, light, talking to it, the live log

The log holds what people said and the page can make the lamp speak, so it asks for a code once
(scripts/panel opens it signed in). Code and session are in /var/lib/lite-panel/access.json; delete
that file and restart to sign everyone out.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import secrets
import select
import subprocess
import sys
import threading
import time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "brain"))
import settings  # noqa: E402
from bus import Bus  # noqa: E402

HOST = os.environ.get("PANEL_HOST", "0.0.0.0")
PORT = int(os.environ.get("PANEL_PORT", "80"))
STATE = Path(os.environ.get("PANEL_STATE", "/var/lib/lite-panel"))
MIXER = ("-c", os.environ.get("MIXER_CARD", "allwinnerhdmi"))  # where device_speaker's volume control lives
PARTS = ["brain", "voice", "name", "body", "light", "camera", "life", "slow", "hermes", "lamps", "controls", "ears", "air", "panel"]
COLOURS = ["warm", "white", "yellow", "orange", "red", "pink", "purple", "blue", "cyan", "green"]
PAGE = Path(__file__).with_name("panel.html")
MOST_STREAMS = 6


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class Mixer:
    def get(self) -> int | None:
        out = subprocess.run(["amixer", *MIXER, "sget", "Speaker"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r"\[(\d+)%\]", out)
        return int(m.group(1)) if m else None

    def set(self, volume: int) -> None:
        subprocess.run(["amixer", "-q", *MIXER, "sset", "Speaker", f"{int(volume)}%"], check=True, timeout=5)


class Panel:
    def __init__(self, bus: Bus, mixer=None, state: Path = STATE):
        self.bus, self.mixer, self.dir = bus, mixer or Mixer(), state
        state.mkdir(parents=True, exist_ok=True)
        self.file = state / "settings.json"
        self.conf = settings.DEFAULTS | self._kept()
        self.access = self._access()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.failures: list[float] = []
        self.streams = 0

    def _kept(self) -> dict:
        kept = {}
        try:
            for k, v in json.loads(self.file.read_text()).items():
                try:
                    kept |= settings.clean({k: v})
                except ValueError as e:
                    log("setting dropped:", e)
        except (OSError, ValueError, AttributeError):
            pass
        try:  # never chosen here: whatever the speaker is at
            if "volume" in kept:
                self.mixer.set(kept["volume"])
            elif (now := self.mixer.get()) is not None:
                kept["volume"] = now
        except (OSError, subprocess.SubprocessError) as e:
            log("no volume control:", e)
        return kept

    def _access(self) -> dict:
        f = self.dir / "access.json"
        if f.exists():
            return json.loads(f.read_text())
        access = {"code": "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(8)),
                  "session": secrets.token_urlsafe(32)}
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as out:
            json.dump(access, out)
        return access

    # ---- settings ------------------------------------------------------------------
    def tell(self) -> None:
        self.bus.publish("settings/state", self.conf, kind="latest")

    def change(self, change: dict) -> None:
        change = settings.clean(change)
        if "volume" in change:
            self.mixer.set(change["volume"])
        self.conf = self.conf | change
        tmp = self.file.with_suffix(".new")
        tmp.write_text(json.dumps(self.conf, indent=1))
        tmp.replace(self.file)
        log("set", change)
        self.tell()

    async def commands(self) -> None:
        async for m in self.bus.subscribe("settings/command"):
            try:
                self.change(m.data or {})
            except Exception as e:  # noqa: BLE001
                log("not set:", e)

    async def run(self) -> None:
        self.loop = asyncio.get_running_loop()
        self.tell()
        server = make_server(self)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        log(f"panel-io ready on port {server.server_address[1]}")
        asyncio.ensure_future(self.commands())
        while True:
            self.bus.alive()
            await asyncio.sleep(1)

    # ---- called from the page's threads: the bus belongs to the loop --------------------
    def on_loop(self, fn, *args):
        async def go():
            return fn(*args)
        return asyncio.run_coroutine_threadsafe(go(), self.loop).result(10)

    def login(self, code: str) -> bool | None:
        """None: too many wrong tries just now."""
        now = time.monotonic()
        self.failures = [t for t in self.failures if now - t < 60]
        if len(self.failures) >= 8:
            return None
        if hmac.compare_digest(code.strip().lower().encode(), self.access["code"].encode()):
            return True
        self.failures.append(now)
        return False

    def look(self) -> dict:
        def read(topic, age=5000):
            m = self.bus.latest(topic, age)
            return (m.data if m else None) or {}
        return {"settings": self.conf, "voice": read("voice/state"), "life": read("life/state"),
                "light": read("light/state"), "camera": read("camera/state"),
                "slide": bool((read("controls/state").get("privacy") or {}).get("muted")),
                "jobs": read("slow/state").get("jobs", []), "doing": read("brain/monitors", 15000),
                "parts": self.parts()}

    # ---- the machine it runs on; sim/lamp.py has its own ----------------------------------
    def page(self) -> bytes:
        return PAGE.read_bytes()

    def parts(self) -> dict:
        states = subprocess.run(["systemctl", "is-active", *[f"lite-{p}" for p in PARTS]],
                                capture_output=True, text=True, timeout=5).stdout.split()
        return dict(zip(PARTS, states))

    def restart(self, part: str) -> None:
        subprocess.Popen(["systemctl", "restart", "--no-block", f"lite-{part}"])

    def journal(self) -> subprocess.Popen:
        return subprocess.Popen(["journalctl", "-f", "-n", "400", "-o", "json", "--output-fields=MESSAGE,_SYSTEMD_UNIT",
                                 *[x for p in PARTS for x in ("-u", f"lite-{p}")]], stdout=subprocess.PIPE)

    def more(self, path: str, page) -> bool:
        """Whether it answered a GET of its own, for someone signed in."""
        return False

    def do(self, d: dict) -> None:
        what, text = d.get("what"), str(d.get("text") or "").strip()[:600]
        if what == "say" and text:
            self.on_loop(self._say, text)
        elif what == "ask" and text:
            self.on_loop(self._event, "voice/heard", {"text": text, "finished": True, "called": True})
        elif what == "hush":
            self.on_loop(self._event, "voice/hush", {})
        elif what == "light":
            colour, level = d.get("colour"), int(d.get("level", 3))
            if colour not in COLOURS or not 1 <= level <= 5:
                raise ValueError("no such light")
            self.on_loop(lambda: self.bus.publish("light/command", {"on": bool(d.get("on", True)), "colour": colour,
                                                                     "level": level}, kind="latest"))
        elif what == "stop":  # a loop the brain's code left running
            self.on_loop(self._event, "brain/stop", {"id": str(d.get("id")), "name": str(d.get("name"))[:80]})
        elif what == "still":
            self.on_loop(self._event, "life/command", {"still": bool(d.get("on"))})
        elif what == "restart" and d.get("part") in PARTS:
            log("restart asked for:", d["part"])
            self.restart(d["part"])
        else:
            raise ValueError("nothing to do")

    def _event(self, topic: str, data: dict) -> None:
        self.bus.publish(topic, data, kind="event")

    def _say(self, text: str) -> None:
        sid = "panel" + secrets.token_hex(4)
        self._event("voice/say_stream", {"id": sid, "text": text, "end": False, "follow": False})
        self._event("voice/say_stream", {"id": sid, "text": "", "end": True, "follow": False})


def make_server(panel: Panel) -> ThreadingHTTPServer:
    class Page(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *a):
            pass

        def reply(self, status: int, body, kind="application/json", **headers):
            data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            for k, v in {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
                         "Referrer-Policy": "no-referrer"}.items():
                self.send_header(k, v)
            for k, v in headers.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            self.wfile.write(data)

        def signed_in(self) -> bool:
            try:
                c = SimpleCookie(self.headers.get("Cookie", "")).get("lamp")
            except Exception:  # noqa: BLE001
                return False
            return bool(c) and hmac.compare_digest(c.value.encode(), panel.access["session"].encode())

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/":
                return self.reply(200, panel.page(), "text/html; charset=utf-8", Content_Security_Policy=(
                    "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; "
                    "img-src data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"))
            if not self.signed_in():
                return self.reply(401, {"error": "sign in"})
            if path == "/api/state":
                return self.reply(200, panel.look())
            if path == "/api/options":
                return self.reply(200, {"voices": {n: d for n, (_, d) in settings.VOICES.items()},
                                        "languages": settings.LANGUAGES, "colours": COLOURS, "parts": PARTS})
            if path == "/api/running":
                m = panel.bus.latest("brain/running", 5000)
                return self.reply(200, (m.data if m else None) or {"reply": None, "loops": []})
            if path == "/api/log":
                return self.stream()
            if not panel.more(path, self):
                self.reply(404, {"error": "not here"})

        def do_POST(self):
            # Another site's page cannot use this one's session: JSON only, from our own address.
            origin = self.headers.get("Origin")
            if (self.headers.get("Content-Type", "").split(";")[0] != "application/json"
                    or origin and origin.split("://")[-1] != self.headers.get("Host")):
                return self.reply(403, {"error": "not from here"})
            try:
                size = int(self.headers.get("Content-Length") or 0)
                if not 0 <= size <= 20_000:
                    return self.reply(413, {"error": "too long"})
                body = json.loads(self.rfile.read(size) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("an object is needed")
                if self.path == "/api/login":
                    ok = panel.login(str(body.get("code") or ""))
                    if ok:
                        return self.reply(200, {}, Set_Cookie=f"lamp={panel.access['session']}; Path=/; HttpOnly; "
                                                              "SameSite=Strict; Max-Age=31536000")
                    return self.reply(429 if ok is None else 403,
                                      {"error": "Too many tries. Wait a minute." if ok is None else "That code is not right."})
                if not self.signed_in():
                    return self.reply(401, {"error": "sign in"})
                if self.path == "/api/set":
                    panel.on_loop(panel.change, body)
                    return self.reply(200, panel.conf)
                if self.path == "/api/do":
                    panel.do(body)
                    return self.reply(200, {})
                self.reply(404, {"error": "not here"})
            except (ValueError, TypeError) as e:
                self.reply(400, {"error": str(e)})
            except (OSError, subprocess.SubprocessError, TimeoutError) as e:
                self.reply(500, {"error": f"{type(e).__name__}: {e}"})

        def stream(self):
            """The journal of every part, live, as server-sent events."""
            if panel.streams >= MOST_STREAMS:
                return self.reply(429, {"error": "too many open logs"})
            panel.streams += 1
            proc = panel.journal()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                buf = b""
                while True:
                    if not select.select([proc.stdout], [], [], 10)[0]:
                        self.wfile.write(b": still here\n\n")
                        self.wfile.flush()
                        continue
                    piece = os.read(proc.stdout.fileno(), 65536)
                    if not piece:
                        return
                    *lines, buf = (buf + piece).split(b"\n")
                    out = [line for raw in lines if (line := journal_line(raw))]
                    if out:
                        self.wfile.write(b"data: " + json.dumps(out, ensure_ascii=False).encode() + b"\n\n")
                        self.wfile.flush()
            except OSError:
                pass  # the page was closed
            finally:
                proc.kill()
                proc.wait()
                panel.streams -= 1

    server = ThreadingHTTPServer((HOST, PORT), Page)
    server.daemon_threads = True
    return server


def journal_line(raw: bytes) -> dict | None:
    try:
        d = json.loads(raw)
        text = d.get("MESSAGE") or ""
        if isinstance(text, list):  # journald gives bytes for lines that are not plain text
            text = bytes(text).decode(errors="replace")
        part = (d.get("_SYSTEMD_UNIT") or "lite-system.service").removeprefix("lite-").removesuffix(".service")
        return {"t": int(d["__REALTIME_TIMESTAMP"]) // 1000, "part": "system" if part == "init.scope" else part, "text": text[:4000]}
    except (ValueError, KeyError, TypeError):
        return None


if __name__ == "__main__":
    asyncio.run(Panel(Bus("panel")).run())
