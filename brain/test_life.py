"""Tests for the lamp's own life, eye and listening window (the eye's need Pillow)."""

import asyncio
import io
import os
import random
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent / "io")]
os.environ.setdefault("PAI_BUS_ROOT", tempfile.mkdtemp(prefix="lbl", dir="/tmp"))

from bus import Bus  # noqa: E402
from life_io import Life, is_quiet  # noqa: E402
from monitors import CURRENT  # noqa: E402
from robot import Robot  # noqa: E402
from window import Window, sentence_over  # noqa: E402

try:
    from PIL import Image, ImageDraw
    import camera_io
except ImportError:
    camera_io = None


class WindowTests(unittest.TestCase):
    def test_silence_closes_on_time(self):
        w = Window(100, 8, 20)
        self.assertEqual(w.left(100), 8)
        self.assertEqual(w.left(108), 0)

    def test_noise_never_passes_the_hard_limit(self):
        w, t = Window(0, 8, 20), 0.0
        while w.left(t) > 0:
            w.sound(t)
            w.words(t)
            t += 0.1
        self.assertAlmostEqual(t, 20, delta=0.2)

    def test_a_sentence_may_finish(self):
        w = Window(0, 8, 20)
        w.words(7.5)
        self.assertEqual(w.until, 11.5)


class SentenceTests(unittest.TestCase):
    def test_a_breath_is_not_the_end(self):
        for t in ("And", "It's", "Also, the", "What are you seeing now,", "Go. Go. That's..."):
            self.assertFalse(sentence_over(t), t)
        for t in ("Can you hear me?", "Look at me, please.", "Stop!"):
            self.assertTrue(sentence_over(t), t)

    def test_the_rest_is_waited_for_briefly(self):
        w = Window(0, 8, 20)
        w.words(3)
        w.breath(3)
        self.assertEqual(w.until, 5.5)
        w.words(5)
        self.assertEqual(w.until, 9)


class LifeTests(unittest.TestCase):
    def live(self, hours, start_hour, someone, resting=True):
        life, out = Life(0, random.Random(1)), []
        for t in range(int(hours * 3600)):
            if someone(t):
                life.saw(t, "motion")
            if (r := life.step(t, (start_hour + t / 3600) % 24, resting)):
                out.append((t, r))
        return life, out

    def test_moments_come_every_few_minutes_with_company(self):
        _, out = self.live(4, 9, lambda t: t % 30 == 0)
        gaps = [b[0] - a[0] for a, b in zip(out[1:], out[2:])]
        self.assertTrue(150 <= len(out) <= 500, len(out))
        self.assertTrue(all(20 <= g <= 120 for g in gaps), gaps)

    def test_still_at_night_and_when_long_alone(self):
        self.assertEqual(self.live(6, 23, lambda t: t % 30 == 0)[1], [])
        _, out = self.live(4, 9, lambda t: t == 0)
        self.assertTrue(all(t < 1900 for t, _ in out), out)

    def test_not_while_talking(self):
        self.assertEqual(self.live(1, 9, lambda t: True, resting=False)[1], [])

    def test_arrival_is_noticed_soon(self):
        _, out = self.live(1, 9, lambda t: t == 0 or t > 2700)
        self.assertTrue(any(2700 < t < 2712 and "came into view" in r for t, r in out), out)

    def test_energy_follows_company_and_night(self):
        life, _ = self.live(1, 9, lambda t: t % 30 == 0)
        self.assertGreaterEqual(life.level(3600, 10), 2)
        self.assertEqual(life.level(3600, 23), 1)
        self.assertEqual(life.level(9999, 12), 1)
        self.assertTrue(is_quiet(23) and is_quiet(3) and not is_quiet(12))

    def test_a_run_of_sounds_perks_once(self):
        life = Life(0)
        self.assertEqual([life.heard_sudden(t) for t in (10, 11, 40, 71)], [True, False, False, True])


class RobotTests(unittest.TestCase):
    def go(self, coro):
        async def run():
            bus = Bus("t")
            try:
                return await asyncio.wait_for(coro(bus, Robot(bus, lambda *a: None)), 5)
            finally:
                bus.close()
        return asyncio.run(run())

    def test_unprompted_speech_is_held_back_but_reminders_are_not(self):
        async def f(bus, robot):
            robot.unprompted = True
            sub = bus.subscribe("voice/say_stream")
            first = await robot.say("hi")  # nobody is there
            CURRENT.set("tea_ready")
            task = robot.say("tea!")
            text = (await sub.recv(2)).data["text"]
            task.cancel()
            return first, text
        first, text = self.go(f)
        self.assertTrue(first.startswith("not said"))
        self.assertEqual(text, "tea!")

    def test_looking_can_be_kept_to_when_asked(self):
        async def f(bus, robot):
            sub = bus.subscribe("camera/see")
            os.environ["SEE_ALONE"] = "0"
            why = await robot.see()
            del os.environ["SEE_ALONE"]
            return why, sub.queue.qsize()
        why, asked = self.go(f)
        self.assertIn("only look when", why)
        self.assertEqual(asked, 0)

    def test_a_gesture_ends_when_the_body_says_over(self):
        async def f(bus, robot):
            import socket
            robot.mood_sock = tempfile.mktemp(dir="/tmp")
            s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            s.bind(robot.mood_sock)
            t = robot.gesture("nod")
            await asyncio.sleep(0.05)  # the body answers what it was sent
            bus.publish("body/gesture", {"name": "nod", "state": "over"}, kind="event")
            r = await t
            s.close()
            os.unlink(robot.mood_sock)
            return r
        self.assertEqual(self.go(f), "over")


@unittest.skipIf(camera_io is None, "needs Pillow")
class CameraTests(unittest.TestCase):
    def jpeg(self, x=None, grey=120):
        im = Image.new("RGB", (320, 240), (grey,) * 3)
        if x is not None:
            ImageDraw.Draw(im).rectangle([x, 60, x + 60, 200], fill=(10, 10, 60))
        b = io.BytesIO()
        im.save(b, "JPEG")
        return b.getvalue()

    def test_stream_is_cut_into_pictures(self):
        a, b = self.jpeg(), self.jpeg(50)
        stream, out, buf = a + b"\0\0" + b + a[:100], [], b""
        for i in range(0, len(stream), 97):
            got, buf = camera_io.split_jpegs(buf + stream[i:i + 97])
            out += got
        self.assertEqual(out, [a, b])

    def test_pick_is_in_order_and_ends_now(self):
        ring = [(t / 2, bytes([t])) for t in range(16)]
        got = camera_io.pick(ring, 7.5, 3, 6)
        self.assertEqual(len(got), 6)
        self.assertEqual([g[0] for g in got], sorted(g[0] for g in got))
        self.assertEqual(got[-1], ring[-1])
        self.assertEqual(len(camera_io.pick(ring, 7.5, 60, 50)), 9)
        self.assertEqual(camera_io.pick([], 0, 3, 6), [])

    def test_motion_counts_but_the_light_changing_does_not(self):
        s = lambda **k: camera_io.small(self.jpeg(**k))  # noqa: E731
        self.assertGreater(camera_io.changed(s(x=40), s(x=140)), camera_io.MOVED)
        self.assertLess(camera_io.changed(s(x=40), s(x=40)), camera_io.MOVED)
        self.assertLess(camera_io.changed(s(grey=100), s(grey=160)), camera_io.MOVED)


if __name__ == "__main__":
    unittest.main()
