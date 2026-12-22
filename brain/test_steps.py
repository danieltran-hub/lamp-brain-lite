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



class RepeatTests(unittest.TestCase):
    """22 December: "any schedule today?" was answered six times over, each printout waking the next copy."""

    REPLY = ('robot.gesture("confused")\nawait robot.say("Let me check...")\nprint("two")\n'
             'await robot.say(f"Only {1 + 1} things.")\n')

    def run_twice(self, second):
        async def go():
            said, moved = [], []

            class Bot:
                def say(self, text):
                    async def speak():
                        said.append(await (text if isinstance(text, Speech) else Speech([text])).text())
                    return asyncio.ensure_future(speak())

                def gesture(self, name):
                    moved.append(name)
            bot, before, runners = Bot(), [], []
            for reply in (self.REPLY, second):
                r = StepRunner({"robot": bot}, bot, before=before)
                for i in range(0, len(reply), 3):  # as it streams
                    r.feed(reply[i:i + 3])
                    await asyncio.sleep(0)
                r.finish()
                await r.wait()
                self.assertEqual(r.errors, [])
                before = before + r.did
                runners.append(r)
            return said, moved, runners[1]
        return asyncio.run(go())

    def test_the_same_reply_again_does_nothing(self):
        said, moved, r = self.run_twice(self.REPLY)
        self.assertEqual((said, moved, r.printed), (["Let me check...", "Only 2 things."], ["confused"], []))
        self.assertEqual(len(r.repeated), 4)

    def test_what_is_new_is_said(self):
        said, _, r = self.run_twice('await robot.say("Let me see: it is two.")\nrobot.gesture("nod")\n')
        self.assertEqual(said[2:], ["Let me see: it is two."])
        self.assertEqual(r.repeated, [])



class LastSentenceTests(unittest.TestCase):
    def play(self, reply, step=5):
        async def go():
            log, t0 = [], time.monotonic()

            class Bot:
                def say(self, text):
                    async def speak():
                        words = await (text if isinstance(text, Speech) else Speech([text])).text()
                        log.append(("say", words))
                        await asyncio.sleep(0.2)
                        log.append(("said", words))
                    return asyncio.ensure_future(speak())

                def move(self, what):
                    log.append(("move", what))

                def sleep(self, s):
                    return asyncio.sleep(s)
            bot = Bot()
            r = StepRunner({"robot": bot}, bot)
            for i in range(0, len(reply), step):
                r.feed(reply[i:i + step])
                await asyncio.sleep(0)
            r.finish()
            await r.wait()
            return log, r.errors, time.monotonic() - t0
        return asyncio.run(go())

    def test_what_follows_the_last_sentence_starts_with_it(self):
        for lead in ("", "robot.move(0)\n"):  # spoken while typed, and not
            log, errors, took = self.play(lead + 'await robot.say("Turning.")\nrobot.move(1)\n')
            log = [x for x in log if x != ("move", 0)]
            self.assertLess(log.index(("move", 1)), log.index(("said", "Turning.")))
            self.assertEqual(errors, [])
            self.assertGreater(took, 0.19)  # the reply is over when the words are

    def test_the_parts_of_a_story_keep_their_movements(self):
        log, _, _ = self.play('await robot.say("One.")\nrobot.move(1)\nawait robot.say("Two.")\nrobot.move(2)\n')
        self.assertLess(log.index(("said", "One.")), log.index(("move", 1)))
        self.assertLess(log.index(("move", 2)), log.index(("said", "Two.")))

    def test_a_sleep_still_waits(self):
        log, _, _ = self.play('await robot.say("Three, two, one.")\nawait robot.sleep(0)\nrobot.move(1)\n')
        self.assertLess(log.index(("said", "Three, two, one.")), log.index(("move", 1)))

    def test_a_value_that_fails_is_still_told(self):
        log, errors, _ = self.play('x = 1\nawait robot.say(f"It is {await robot.nothing()}")\nrobot.move(1)\n')
        self.assertIn("nothing", errors[0])
        self.assertEqual(len(errors), 1)


if __name__ == "__main__":
    unittest.main()
