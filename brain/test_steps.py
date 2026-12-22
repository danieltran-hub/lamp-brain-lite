"""Tests for the streaming step runner: `python3 -m unittest brain/test_steps.py`."""

import asyncio
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from steps import Speech, StepRunner  # noqa: E402


class FakeRobot:
    def __init__(self):
        self.t0 = time.monotonic()
        self.log: list[tuple[int, str]] = []

    def at(self, what):
        self.log.append((round((time.monotonic() - self.t0) * 1000), what))

    async def say(self, text):
        if not isinstance(text, Speech):
            text = Speech([str(text)])
        async for c in text.chunks():
            self.at("tts:" + c)
        self.at("said")
        return "spoken"

    def light(self, colour):
        self.at("light:" + colour)

    async def gesture(self, name):
        self.at("gesture:" + name)
        await asyncio.sleep(0.05)


async def stream(runner: StepRunner, text: str, step: int = 3, delay: float = 0.01):
    for i in range(0, len(text), step):
        runner.feed(text[i:i + step])
        await asyncio.sleep(delay)
    runner.finish()
    await runner.wait()


class StepTests(unittest.TestCase):
    def run_code(self, code, **kw):
        async def go():
            robot = FakeRobot()
            ns = {"robot": robot, "asyncio": asyncio}
            r = StepRunner(ns, robot)
            await stream(r, code, **kw)
            return robot, r, ns
        return asyncio.run(go())

    def test_speaks_before_string_is_finished(self):
        code = 'await robot.say("Hello there, I am a little lamp and I like light.")\nrobot.light("blue")\n'
        robot, r, _ = self.run_code(code)
        tts = [w for _, w in robot.log if w.startswith("tts:")]
        self.assertGreater(len(tts), 3, robot.log)  # streamed in pieces
        self.assertEqual("".join(t[4:] for t in tts), "Hello there, I am a little lamp and I like light.")
        first_tts = next(t for t, w in robot.log if w.startswith("tts:"))
        light = next(t for t, w in robot.log if w.startswith("light:"))
        self.assertLess(first_tts, light)
        self.assertEqual(r.errors, [])

    def test_fstring_value_is_spliced_once(self):
        code = ('async def temp():\n    await asyncio.sleep(0.2)\n    return 31\n'
                'await robot.say(f"It feels like {await temp()} degrees.")\n')
        robot, r, _ = self.run_code(code)
        text = "".join(w[4:] for _, w in robot.log if w.startswith("tts:"))
        self.assertEqual(text, "It feels like 31 degrees.")
        self.assertEqual(r.errors, [])

    def test_live_say_with_value_after_literal(self):
        code = ('x = 5\n'
                'await robot.say(f"I counted to {x} and then I stopped counting.")\n')
        robot, r, _ = self.run_code(code)
        text = "".join(w[4:] for _, w in robot.log if w.startswith("tts:"))
        self.assertEqual(text, "I counted to 5 and then I stopped counting.")

    def test_fences_and_order(self):
        code = '```python\nrobot.light("red")\nawait robot.gesture("nod")\nrobot.light("blue")\n```\n'
        robot, r, _ = self.run_code(code)
        self.assertEqual([w for _, w in robot.log], ["light:red", "gesture:nod", "light:blue"])

    def test_error_stops_script_and_is_reported(self):
        code = 'robot.light("red")\nundefined_thing()\nrobot.light("blue")\n'
        robot, r, _ = self.run_code(code)
        self.assertEqual([w for _, w in robot.log], ["light:red"])
        self.assertIn("NameError", r.errors[0])

    def test_multiline_blocks(self):
        code = ('for c in ["red", "green"]:\n    robot.light(c)\nif True:\n    robot.light("x")\n'
                'else:\n    robot.light("y")\n')
        robot, r, _ = self.run_code(code)
        self.assertEqual([w for _, w in robot.log], ["light:red", "light:green", "light:x"])

    def test_namespace_persists_defs(self):
        async def go():
            robot = FakeRobot()
            ns = {"robot": robot, "asyncio": asyncio}
            seen = {}
            r1 = StepRunner(ns, robot, on_source=lambda n, s: seen.__setitem__(n, s))
            await stream(r1, "def double(x):\n    return 2 * x\n")
            r2 = StepRunner(ns, robot)
            await stream(r2, "robot.light(str(double(21)))\n")
            return robot, seen
        robot, seen = asyncio.run(go())
        self.assertEqual(robot.log[-1][1], "light:42")
        self.assertIn("def double", seen["double"])


if __name__ == "__main__":
    unittest.main()
