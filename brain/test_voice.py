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


    async def test_what_has_a_time_is_ready_before_it_and_spoken_at_it(self):
        now = lambda: time.clock_gettime(time.CLOCK_MONOTONIC_RAW)  # noqa: E731
        wrote, states, real = [], [], self.v.speaker.write

        async def write(pcm):
            wrote.append(now())
            await real(pcm)
        self.v.speaker.write, self.v.set_state = write, lambda s: (states.append(s), setattr(self.v, "state", s))
        first, second = now() + 0.8, now() + 3.2
        one, two = self.robot.say("One!", at=first), self.robot.say("Three!", at=second)
        await asyncio.sleep(1.2)
        await self.v.interrupt(self.v.held)  # the wake word: only what is being said is cut
        self.assertEqual(await asyncio.wait_for(one, 2), "interrupted")
        self.assertEqual(await asyncio.wait_for(two, 5), "spoken")
        self.assertEqual(len(wrote), 2)
        self.assertLess(max(abs(wrote[0] - first), abs(wrote[1] - second)), 0.03)
        self.assertEqual(states[:3], ["speaking", "resting", "speaking"])  # it does not count as speaking in between
        three = self.robot.say("Never.", at=now() + 1.5)
        await asyncio.sleep(0.6)
        three.cancel()  # a person speaks: robot.hush()
        await asyncio.sleep(1.3)
        self.assertEqual(len(wrote), 2)


    async def test_a_connection_that_hangs_is_replaced_in_time(self):
        now = lambda: time.clock_gettime(time.CLOCK_MONOTONIC_RAW)  # noqa: E731
        class Hangs(FakeTts):
            async def send(self, raw):
                pass
        async def hangs():
            return Hangs()
        async def fresh():
            return FakeTts(), time.monotonic()
        self.v.take_tts, self.v._open_tts, wrote, real = hangs, fresh, [], self.v.speaker.write

        async def write(pcm):
            wrote.append(now())
            await real(pcm)
        self.v.speaker.write = write
        due = now() + 3
        self.assertEqual(await asyncio.wait_for(self.robot.say("Merry Christmas!", at=due), 8), "spoken")
        self.assertLess(abs(wrote[0] - due), 0.03)


if __name__ == "__main__":
    unittest.main()
