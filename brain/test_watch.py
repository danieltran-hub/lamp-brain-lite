"""Tests for monitors written by the slow model: the trial, the retries, the guards. The model is scripted."""

import asyncio
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ.setdefault("PAI_BUS_ROOT", tempfile.mkdtemp(prefix="lbw", dir="/tmp"))

from bus import Bus  # noqa: E402
from defaults import DEFAULT_MONITORS  # noqa: E402
from monitors import MAY_WATCH, Monitors  # noqa: E402
from steps import StepRunner  # noqa: E402
from trial import check, trial  # noqa: E402
from watch import EVENTS, PROMPT, Watcher, with_words  # noqa: E402

# What the fast model wrote on 22 December: right to read, wrong to run.
NAIVE = '''@on("life/state")
async def say_hello(m):
    if (m.data or {}).get("someone"):
        await robot.gesture("greeting")
        await robot.say("Hello!")'''
GOOD = PROMPT[PROMPT.index('    @on("life/state")'):PROMPT.index("STATES are sent")]
GOOD = "\n".join(l[4:] for l in GOOD.rstrip().splitlines())  # the example in the prompt itself, with its remarks beside it
GOOD = "\n".join(l[:62].rstrip() if i in (0, 1) else l[:34].rstrip() if i == 2 else l for i, l in enumerate(GOOD.splitlines()))
GOOD = GOOD.replace(GOOD.splitlines()[0], '@on("life/state")')
STATES = {"life/state": {"someone": True, "still": True}}
AWAY = {"minutes": 40, "changes": [[60, "life/state", {"someone": False}], [900, "life/state", {"someone": True}]], "acts": 1}
QUIET = {"minutes": 40, "changes": [[60, "life/state", {"someone": False}], [200, "life/state", {"someone": True}]], "acts": 0}


class TrialTests(unittest.TestCase):
    def test_the_hello_that_never_ends_is_caught(self):
        bad = trial(NAIVE, STATES, [AWAY])
        self.assertIn("still acted 1801 times", bad[0])

    def test_the_example_in_the_prompt_passes(self):
        self.assertEqual(check(GOOD, {"life/state"}, set()), [])
        self.assertEqual(trial(GOOD, STATES, [AWAY, QUIET]), [])
        self.assertEqual(len(trial(GOOD, STATES, [QUIET | {"acts": 1}])), 1)

    def test_clock_cron_events_and_stop(self):
        code = ('@cron("0 9 * * *")\nasync def nine():\n    import datetime\n    if datetime.datetime.now().hour == 9:\n        wake("nine")\n\n'
                '@on("controls/touch")\nasync def once(m):\n    robot.say("hi")\n    stop("once")\n')
        story = {"start": "2026-12-22 08:55:00", "minutes": 10, "changes": [[5, "controls/touch", {}], [9, "controls/touch", {}]], "acts": 2}
        self.assertEqual(trial(code, STATES, [story]), [])

    def test_what_is_seen_without_running(self):
        bad = check('import os\n@on("room/smell")\nasync def heard(m):\n    import subprocess\n', {"life/state"}, {"heard"})
        self.assertEqual(len(bad), 5, bad)  # top level, topic, name, and two imports


class WatcherTests(unittest.TestCase):
    def go(self, answers, test, source=None, spare=None):
        async def run():
            events, asked, state = [], [], Path(tempfile.mkdtemp())
            bus = Bus("watcht")
            bus.publish("life/state", STATES["life/state"], kind="latest")
            mons = Monitors(bus, lambda p, s, t: events.append((p, s, t)), str(state / "monitors.json"), DEFAULT_MONITORS)

            class Deep:
                async def complete(self, system, messages, max_tokens=0):
                    if spare:
                        raise RuntimeError("HTTP 429")
                    asked.append(messages[-1]["content"])
                    return json.dumps(answers[len(asked) - 1])

            async def install(code):
                r = StepRunner({"robot": None, **mons.api()}, None, on_source=mons.set_source)
                r.feed(code + "\n")
                r.finish()
                await r.wait()
                return r.errors
            if source:
                await install(source)
            w = Watcher(bus, mons.emit, mons, Deep(), spare, install, state / "watch.json", lambda *a: None)
            try:
                await test(w, mons, events, asked)
            finally:
                for m in list(mons.all.values()):
                    m.task.cancel()
                bus.close()
        asyncio.run(run())

    async def ask(self, w, what):
        MAY_WATCH.set(False)  # as in a turn of the fast brain
        w.watch(what)
        w.watch(what)  # a reply done over: still one wish
        self.assertEqual(json.loads(w.file.read_text()), [what])
        await asyncio.gather(*w.tasks)
        self.assertEqual(json.loads(w.file.read_text()), [])

    def test_a_wrong_one_is_sent_back_and_the_right_one_runs(self):
        async def t(w, mons, events, asked):
            await self.ask(w, "say hello when someone arrives")
            self.assertEqual(len(asked), 2)
            self.assertIn("still acted 1801 times", asked[1])
            self.assertIn("greet_arrival", mons.all)
            self.assertIn("greet_arrival", mons.saved_sources())
            self.assertEqual([e[0] for e in events], ["low"])
        self.go([{"code": NAIVE, "stories": [AWAY]}, {"code": GOOD, "stories": [AWAY, QUIET], "summary": "greets"}], t)

    def test_what_cannot_be_sensed_is_told(self):
        async def t(w, mons, events, asked):
            await self.ask(w, "tell me when it smells of smoke")
            self.assertEqual((events[0][0], len(events), mons.all), ("high", 1, {}))
            self.assertIn("no smell", events[0][2])
        self.go([{"cannot": "The lamp has no smell."}], t)

    def test_one_that_ran_away_is_made_again_from_the_first_words(self):
        async def t(w, mons, events, asked):
            await self.ask(w, "say hello when someone arrives")
            self.assertTrue(w.runaway("greet_arrival", "it acted 21 times"))
            mons.stop("greet_arrival")
            await asyncio.gather(*w.tasks)
            self.assertIn("say hello when someone arrives", asked[1])
            self.assertIn("it acted 21 times", asked[1])
            self.assertIn("greet_arrival", mons.all)
            self.assertFalse(w.runaway("greet_arrival", "again"))  # once an hour, then the person is asked
            self.assertEqual({e[0] for e in events}, {"low"})
        good = {"code": GOOD, "stories": [AWAY, QUIET], "summary": "greets"}
        self.go([good, good], t)

    def test_the_fast_model_stands_in(self):
        class Spare:
            async def complete(self, system, messages, max_tokens=0):
                return json.dumps({"code": GOOD, "stories": [AWAY, QUIET], "summary": "greets"})

        async def t(w, mons, events, asked):
            await self.ask(w, "say hello when someone arrives")
            self.assertIn("greet_arrival", mons.all)
        self.go([], t, spare=Spare())

    def test_ending_one_but_never_a_built_in(self):
        async def t(w, mons, events, asked):
            await self.ask(w, "stop hearing and greeting")
            self.assertIn("built in", asked[1])
            self.assertEqual(list(mons.all), ["heard"])
        self.go([{"stop": ["heard"]}, {"stop": ["greet_arrival"], "summary": "gone"}], t, GOOD + "\n\n" + DEFAULT_MONITORS["heard"])

    def test_a_loop_without_end_does_not_hang_the_brain(self):
        import watch
        async def t(w, mons, events, asked):
            real, watch.asyncio.wait_for = asyncio.wait_for, lambda c, s: real(c, 1.5)
            try:
                t0 = time.monotonic()
                await self.ask(w, "x")
            finally:
                watch.asyncio.wait_for = real
            self.assertLess(time.monotonic() - t0, 8)
            self.assertEqual((events[0][0], mons.all), ("high", {}))
        loop = '@on("life/state")\nasync def x(m):\n    while True: pass\n'
        self.go([{"code": loop, "stories": [AWAY]}] * 3, t)


class GuardTests(unittest.TestCase):
    def go(self, test):
        async def run():
            events, bus = [], Bus("guardt")
            mons = Monitors(bus, lambda p, s, t: events.append((p, s, t)), tempfile.mktemp(), DEFAULT_MONITORS)
            await test(mons, events)
            for m in list(mons.all.values()):
                m.task.cancel()
            bus.close()
        asyncio.run(run())

    def test_what_was_said_goes_along(self):
        text = with_words("When touched: say ouch", '"next time I touch you, say ouch"')
        self.assertEqual(text.split("\n")[0], "When touched: say ouch")
        self.assertIn('word for word: "next time I touch you, say ouch"', text)
        self.assertEqual(with_words("When touched: say ouch", ""), "When touched: say ouch")

    def test_the_fast_brain_is_sent_to_watch(self):
        async def t(mons, events):
            MAY_WATCH.set(False)
            for make in (lambda: mons.on("life/state"), lambda: mons.at("17:30"), lambda: mons.every(60), lambda: mons.cron("0 8 * * *")):
                with self.assertRaisesRegex(ValueError, "watch\\("):
                    make()
            with self.assertRaisesRegex(ValueError, "after\\(seconds"):
                mons.after(60)
            self.assertEqual(await mons.after(60, "say boo, loudly"), "say_boo_loudly")  # its own: a wait with a message
        self.go(t)

    def test_stopping(self):
        async def t(mons, events):
            async def heard(m): pass
            async def tea(): pass
            mons.on("voice/heard")(heard)
            mons.after(60)(tea)
            with self.assertRaisesRegex(ValueError, "have: heard, tea"):
                mons.stop("te")
            with self.assertRaisesRegex(ValueError, "stays"):
                mons.stop("heard")
            self.assertTrue(mons.stop(tea))
            self.assertEqual(list(mons.all), ["heard"])
        self.go(t)

    def test_one_that_goes_off_all_the_time_is_stopped(self):
        async def t(mons, events):
            async def noisy(): mons.wake("again")
            async def playing(m): mons.wake(m.data["colour"])
            async def calm(): mons.emit("low", "calm", "x")
            mons.every(0.05)(noisy)
            mons.every(0.05)(calm)
            await asyncio.sleep(1)
            self.assertEqual(sum(s == "noisy" for _, s, _ in events), 7)
            self.assertIn("was stopped", [e for e in events if e[1] == "error"][0][2])
            self.assertEqual(list(mons.all), ["calm"])
            mons.on("light/state")(playing)  # a person tries ten colours: each is news
            await asyncio.sleep(0.1)
            for i in range(10):
                mons.bus.publish("light/state", {"colour": f"c{i}"}, kind="latest")
                await asyncio.sleep(0.03)
            self.assertEqual(sum(s == "playing" for _, s, _ in events), 10)
            self.assertIn("playing", mons.all)
            for i in range(10):  # the same news again and again is not
                mons.bus.publish("light/state", {"colour": "c1"}, kind="latest")
                await asyncio.sleep(0.03)
            self.assertNotIn("playing", mons.all)
        self.go(t)


if __name__ == "__main__":
    unittest.main()
