"""Tests for the settings and the control page's server."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent / "io")]
os.environ.setdefault("PAI_BUS_ROOT", tempfile.mkdtemp(prefix="lbp", dir="/tmp"))
import panel_io  # noqa: E402
import settings  # noqa: E402
from bus import Bus  # noqa: E402


class FakeMixer:
    volume = 28

    def get(self):
        return self.volume

    def set(self, v):
        self.volume = v


class PanelTests(unittest.TestCase):
    def go(self, test):
        async def run():
            panel_io.log = lambda *a: None
            panel_io.PORT = 0
            bus, state = Bus("panelt"), Path(tempfile.mkdtemp())
            panel = panel_io.Panel(bus, FakeMixer(), state)
            panel.loop = asyncio.get_running_loop()
            panel.look = lambda: {"settings": panel.conf}
            server = panel_io.make_server(panel)
            loop = asyncio.get_running_loop()
            loop.run_in_executor(None, server.serve_forever)
            base = f"http://127.0.0.1:{server.server_address[1]}"

            def ask(path, body=None, cookie=None, **headers):
                h = {"Content-Type": "application/json"} | ({"Cookie": f"lamp={cookie}"} if cookie else {}) | headers
                req = urllib.request.Request(base + path, json.dumps(body).encode() if body is not None else None, h)
                try:
                    with urllib.request.urlopen(req, timeout=5) as r:
                        return r.status, r.read(), r.headers
                except urllib.error.HTTPError as e:
                    return e.code, e.read(), e.headers
            try:
                await test(panel, bus, lambda *a, **k: asyncio.to_thread(ask, *a, **k), state)
            finally:
                await asyncio.to_thread(server.shutdown)
                server.server_close()
                bus.close()
        asyncio.run(run())

    def test_nothing_without_the_code(self):
        async def t(panel, bus, ask, state):
            self.assertEqual((await ask("/"))[0], 200)
            for path, body in (("/api/state", None), ("/api/log", None), ("/api/set", {"volume": 90}),
                               ("/api/do", {"what": "say", "text": "x"})):
                self.assertEqual((await ask(path, body))[0], 401, path)
                self.assertEqual((await ask(path, body, cookie="wrong"))[0], 401, path)
            self.assertEqual(panel.mixer.volume, 28)
            self.assertEqual((await ask("/api/login", {"code": "nope"}))[0], 403)
            status, _, headers = await ask("/api/login", {"code": panel.access["code"].upper()})
            self.assertEqual(status, 200)
            self.assertIn("HttpOnly", headers["Set-Cookie"])
            for _ in range(8):
                await ask("/api/login", {"code": "nope"})
            self.assertEqual((await ask("/api/login", {"code": panel.access["code"]}))[0], 429)
        self.go(t)

    def test_other_sites_cannot_use_the_session(self):
        async def t(panel, bus, ask, state):
            c = panel.access["session"]
            self.assertEqual((await ask("/api/set", {"volume": 90}, c, Origin="http://evil.example"))[0], 403)
            self.assertEqual((await ask("/api/set", {"volume": 90}, c, **{"Content-Type": "text/plain"}))[0], 403)
            self.assertEqual(panel.mixer.volume, 28)
        self.go(t)

    def test_a_change_is_applied_told_and_kept(self):
        async def t(panel, bus, ask, state):
            c = panel.access["session"]
            status, body, _ = await ask("/api/set", {"volume": 55, "voice": "George"}, c)
            self.assertEqual((status, json.loads(body)["voice"]), (200, "George"))
            self.assertEqual(panel.mixer.volume, 55)
            self.assertEqual(settings.current(bus)["voice"], "George")
            self.assertEqual((await ask("/api/set", {"voice": "Nobody"}, c))[0], 400)
            self.assertEqual((await ask("/api/set", {"volume": "loud"}, c))[0], 400)
            again = panel_io.Panel(bus, FakeMixer(), state)
            self.assertEqual((again.conf["volume"], again.mixer.volume, again.access), (55, 55, panel.access))
        self.go(t)

    def test_saying_and_asking(self):
        async def t(panel, bus, ask, state):
            c = panel.access["session"]
            said, heard = bus.subscribe("voice/say_stream"), bus.subscribe("voice/heard")
            await ask("/api/do", {"what": "say", "text": "hi"}, c)
            m = await said.recv(2)
            self.assertEqual((m.data["text"], m.data["follow"]), ("hi", False))
            await ask("/api/do", {"what": "ask", "text": "who are you?"}, c)
            self.assertTrue((await heard.recv(2)).data["finished"])
            self.assertEqual((await ask("/api/do", {"what": "restart", "part": "ssh; rm"}, c))[0], 400)
        self.go(t)

    def test_clean_and_quiet(self):
        self.assertEqual(settings.clean({"volume": 400, "speed": 0.1}), {"volume": 100, "speed": 0.7})
        with self.assertRaises(ValueError):
            settings.clean({"shell": 1})
        night, never = settings.DEFAULTS, settings.DEFAULTS | {"quiet_from": 5, "quiet_to": 5}
        self.assertTrue(settings.is_quiet(23, night) and settings.is_quiet(3, night) and not settings.is_quiet(12, night))
        self.assertFalse(any(settings.is_quiet(h, never) for h in range(24)))


if __name__ == "__main__":
    unittest.main()
