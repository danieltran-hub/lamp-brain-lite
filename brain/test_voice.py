"""Speech in parts: the next part is made while the one before it is still heard."""

import asyncio
import base64
import json
import os
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent / "io")]
try:
    import websockets  # noqa: F401
except ImportError:
    sys.modules["websockets"] = types.ModuleType("websockets")
import voice_io  # noqa: E402
from bus import Bus  # noqa: E402
from robot import Robot  # noqa: E402

SLOW, PART = 0.3, 1.5  # seconds to the first audio; seconds of audio in a part


class FakeTts:
    def __init__(self):
        self.q = asyncio.Queue()

    async def send(self, raw):
        if json.loads(raw)["text"] == "":
            await asyncio.sleep(SLOW)
            self.q.put_nowait({"audio": base64.b64encode(bytes(int(PART * 48000))).decode()})
            self.q.put_nowait({"isFinal": True})

    def __aiter__(self):
        return self

    async def __anext__(self):
        return json.dumps(await self.q.get())

    async def close(self):
        pass


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = tempfile.mkdtemp(prefix="vt", dir="/tmp")
        cred = Path(root, "credential")
        cred.write_text("x")
        voice_io.CREDENTIAL = str(cred)
        real = voice_io.Bus
        voice_io.Bus = lambda name: Bus(name, root)
        self.v = voice_io.VoiceIO()
        voice_io.Bus = real
        self.heard = []  # (from, to) of each piece of audio
        self.v.start_listening = lambda why: None

        async def tts():
            return FakeTts()

        async def write(pcm):
            sp, now = self.v.speaker, time.monotonic()
            begin = max(sp.until, now)
            sp.until = begin + len(pcm) / 48000
            self.heard.append((begin, sp.until))

        async def cut():
            self.v.speaker.until = 0.0
        self.v.take_tts, self.v.speaker.write, self.v.speaker.cut = tts, write, cut
        self.loops = [asyncio.ensure_future(x) for x in (self.v.say_loop(), self.v.hush_loop())]
        self.robot = Robot(Bus("brain", root), lambda *a: None, run_dir=root)
        self.robot.ends.listen("voice/say_done")
        await asyncio.sleep(0.05)

    async def asyncTearDown(self):
        for t in self.loops:
            t.cancel()

    async def test_parts_follow_each_other_without_a_pause(self):
        t0 = time.monotonic()
        for n in range(3):
            self.assertEqual(await self.robot.say(f"Part {n}."), "spoken")
        self.assertLess(time.monotonic() - t0, SLOW + 3 * PART)
        await asyncio.sleep(1.1)
        self.assertEqual(len(self.heard), 3)
        for (_, end), (begin, _) in zip(self.heard, self.heard[1:]):
            self.assertLess(begin - end, 0.1)
            self.assertGreaterEqual(begin, end)
        self.assertEqual(self.v.state, "resting")

    async def test_a_hush_stops_the_parts_behind_it_too(self):
        says = [self.robot.say(f"Part {n}.") for n in range(3)]
        await asyncio.sleep(SLOW + 0.4)
        self.assertEqual(self.v.state, "speaking")
        self.robot.hush()
        await asyncio.gather(*says, return_exceptions=True)
        await asyncio.sleep(PART)
        self.assertEqual((len(self.heard), self.v.state, self.v.says), (1, "resting", {}))


if __name__ == "__main__":
    unittest.main()
