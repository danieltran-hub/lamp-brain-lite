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

    def cut(self, code, after, written=None):
        """What is left when it is cut `after` seconds; written: only so much of the code had come by then."""
        async def go():
            robot = FakeRobot()
            r = StepRunner({"robot": robot, "asyncio": asyncio}, robot)
            r.feed(code if written is None else code[:written])
            if written is None:
                r.finish()
            await asyncio.sleep(after)
            r.cancel()
            await asyncio.sleep(0)
            left = r.left
            r.cancel()  # a second time changes nothing
            self.assertEqual(r.left, left)
            return left, [w for _, w in robot.log]
        return asyncio.run(go())

    def test_cut_says_what_never_ran(self):
        code = 'robot.light("blue")\nawait asyncio.sleep(5)\n# then\nrobot.light("off")\nfor i in range(2):\n    robot.light("red")\n'
        left, log = self.cut(code, 0.05)
        self.assertEqual(log, ["light:blue"])
        self.assertEqual(left, ("await asyncio.sleep(5)", 'robot.light("off")\nfor i in range(2):\n    robot.light("red")'))

    def test_cut_while_it_is_still_written(self):
        code = 'await asyncio.sleep(5)\nrobot.light("off")\nrobot.light("red")\n'
        left, _ = self.cut(code, 0.05, code.index('robot.light("red")') + 5)
        self.assertEqual(left, ("await asyncio.sleep(5)", 'robot.light("off")'))

    def test_cut_in_a_sentence_leaves_the_sentence_to_the_robot(self):
        left, _ = self.cut('await robot.say(f"One {await asyncio.sleep(5)}")\nrobot.light("off")\nawait robot.say("Two")\n', 0.05)
        self.assertEqual(left, ("", 'robot.light("off")\nawait robot.say("Two")'))

    def test_the_next_turn_is_told_once(self):
        from types import SimpleNamespace as NS
        from brain import Brain

        async def go():
            robot = FakeRobot()
            b = object.__new__(Brain)
            b.pending, b.unanswered, b.turn, b.robot = [], "", None, NS(hush=lambda: None)
            b.runner = StepRunner({"robot": robot, "asyncio": asyncio}, robot)
            b.runner.feed('await asyncio.sleep(5)\nrobot.light("off")\n')
            b.runner.finish()
            await asyncio.sleep(0.02)
            await b.steer()
            self.assertEqual(len(b.pending), 1)
            self.assertIn('never ran, so it is not done (do it now only if it still fits):\nrobot.light("off")', b.pending[0])
            b.turn = asyncio.ensure_future(asyncio.sleep(5))  # cut again before that turn has any code
            await b.steer()
            self.assertEqual(len(b.pending), 1)
        asyncio.run(go())

    def test_nothing_left_when_all_of_it_ran(self):
        self.assertEqual(self.cut('robot.light("blue")\n', 0.05)[0], ("", ""))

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

    def test_a_forgotten_last_bracket_is_closed(self):
        robot, r, _ = self.run_code('robot.light("red")\nrobot.light("blue"')
        self.assertEqual(([w for _, w in robot.log], r.errors), (["light:red", "light:blue"], []))

    def test_code_written_as_a_tool_call_runs(self):
        for code in ('<tool_call>\n<function=robot.light("red")\nrobot.light("blue")\n</parameter>\n</function>\n</tool_call>',
                     '<tool_call>\n<function=robot.light("red")</robot.light>\n<tool_call>\n<function=robot.light("blue")</robot.light>'):
            robot, r, _ = self.run_code(code)
            self.assertEqual(([w for _, w in robot.log], r.errors), (["light:red", "light:blue"], []))
        robot, r, _ = self.run_code('<tool_call>\n<function=robot.light>\n<parameter=colour>\nred\n</parameter>\n</function>')
        self.assertTrue(r.errors and not robot.log)  # not code: the brain is told
        robot, r, _ = self.run_code('await robot.say("in HTML, </b> ends <b>")')
        self.assertIn("</b> ends <b>", "".join(w[4:] for _, w in robot.log if w.startswith("tts:")))
        robot, r, _ = self.run_code('`robot.light("red")`\n`pass`\n</invoke>')
        self.assertEqual(([w for _, w in robot.log], r.errors), (["light:red"], []))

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

    def test_a_plain_function_that_waits_is_mended(self):
        async def go():
            robot = FakeRobot(); ns = {"robot": robot}
            for text in ('def party():\n    robot.light("pink")\n    await robot.say("Woohoo!")\n\nparty()\nfor i in range(2):\n    party()\n',
                         'def twice():\n    party()\n    party()\n\nif 1 < 2:\n    twice()\n'):  # and it is there in the next reply
                r = StepRunner(ns, robot)
                r.feed(text)
                r.finish()
                await r.wait()
                self.assertEqual(r.errors, [])
            self.assertEqual([w for _, w in robot.log if w == "said"], ["said"] * 5)
        asyncio.run(go())

    def test_a_sleep_still_waits(self):
        log, _, _ = self.play('await robot.say("Three, two, one.")\nawait robot.sleep(0)\nrobot.move(1)\n')
        self.assertLess(log.index(("said", "Three, two, one.")), log.index(("move", 1)))

    def test_a_value_that_fails_is_still_told(self):
        log, errors, _ = self.play('x = 1\nawait robot.say(f"It is {await robot.nothing()}")\nrobot.move(1)\n')
        self.assertIn("nothing", errors[0])
        self.assertEqual(len(errors), 1)

    def test_lookups_never_used(self):
        from steps import unused_lookups
        for code, names in (("a = weather('x')\nb = await web.search('y')\n", ["a", "b"]),
                            ("a, b = weather('x'), weather('y')\nawait robot.say(f'{await a}')\n", ["b"]),
                            ("w = await weather('x')\nif w.temperature < 3:\n    robot.light('blue')\n", []),
                            ("n = random.randint(1, 6)\nt = robot.gesture('nod')\n", []), ("a = (", [])):
            self.assertEqual(unused_lookups(code), names, code)

    def test_a_part_of_a_looked_up_value(self):
        class Said:
            def __init__(self):
                self.said = []

            def say(self, t):
                async def go():
                    self.said.append(await (t if isinstance(t, Speech) else Speech([t])).text())
                return asyncio.ensure_future(go())

        async def one(line, live):
            started = []

            async def look(n):
                started.append(n)
                await asyncio.sleep(0.05)
                return {"v": n}
            robot = Said()
            r = StepRunner({"look": look, "robot": robot, "yes": True}, robot)
            for part in (list(line) if live else [line]):
                r.feed(part)
                await asyncio.sleep(0)
            r.finish()
            t = asyncio.get_running_loop().time()
            await r.wait()
            return robot.said, r.errors, asyncio.get_running_loop().time() - t

        async def go():
            for line, want in (("f\"It is {(await look(3))['v']} now.\"", "It is 3 now."),
                               ("f\"{(await look(1))['v'] + (await look(2))['v']}, and {(await look(5))['v']:03d}\"", "3, and 005"),
                               ("f\"So {(await look(4))['v'] if yes else 0} it is.\"", "So 4 it is."),
                               ("f\"So {[(await look(i))['v'] for i in (1, 2)]} it is.\"", "So [1, 2] it is.")):
                for live in (False, True):
                    said, errors, took = await one(f"await robot.say({line})\n", live)
                    self.assertEqual((said, errors), ([want], []), (line, live))
                    if "look(5)" in line:
                        self.assertLess(took, 0.12)  # three at once, not one after the other
        asyncio.run(go())

    def test_lookups_start_ahead_and_together(self):
        class Lookups:
            AHEAD = ("weather",)

            def __init__(self):
                self.asked, self.going = [], {}

            def weather(self, place, day="now"):
                if place not in self.going:
                    self.asked.append(place)

                    async def go():
                        await asyncio.sleep(0.1)
                        return f"dry in {place}"
                    self.going[place] = asyncio.ensure_future(go())
                return self.going[place]

        async def one(code):
            look = Lookups()
            ns = {"weather": look.weather, "sleep": asyncio.sleep, "out": []}
            r = StepRunner(ns, None)
            t = asyncio.get_running_loop().time()
            r.feed(code)
            r.finish()
            await r.wait()
            self.assertEqual(r.errors, [])
            return ns["out"], look.asked, asyncio.get_running_loop().time() - t

        async def go():
            out, asked, took = await one("await sleep(0.1)\na = await weather('x')\nb = await weather('y')\nout.append(a + ', ' + b)\n")
            self.assertEqual((out, asked), (["dry in x, dry in y"], ["x", "y"]))
            self.assertLess(took, 0.19)  # one after the other: 0.3
            _, asked, _ = await one("if out:\n    await weather('x')\ny = 'z'\nout.append(await weather(y))\n")
            self.assertEqual(asked, ["z"])  # what may not be reached is not asked for
        asyncio.run(go())

    def test_gather_and_any_of(self):
        async def go():
            ended = []
            ns = {"asyncio": asyncio, "ended": ended, "out": []}
            r = StepRunner(ns, None)
            r.feed("""async def f(n, wait):
    try:
        await asyncio.sleep(wait)
        if n < 0:
            raise ValueError(n)
        return n
    except asyncio.CancelledError:
        ended.append(n)
        raise

out.append(await gather(f(1, 0.05), f(2, 0.01), 3))
out.append(await any_of(f(4, 5), f(-1, 0.01), f(5, 0.05)))
gather(f(6, 0))
""")
            r.finish()
            await r.wait()
            self.assertEqual((r.errors, ns["out"], ended), ([], [[1, 2, 3], 5], [4]))
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
