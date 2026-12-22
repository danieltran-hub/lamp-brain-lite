"""Tests for monitors and the context: `python3 -m unittest discover brain`."""

import asyncio
import datetime as dt
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
os.environ["PAI_BUS_ROOT"] = tempfile.mkdtemp(prefix="lbt", dir="/tmp")

from bus import Bus  # noqa: E402
from context import Context, Memory  # noqa: E402
from defaults import DEFAULT_MONITORS  # noqa: E402
from monitors import Cron, Monitors  # noqa: E402
from steps import StepRunner  # noqa: E402


class CronTests(unittest.TestCase):
    def test_fields(self):
        c = Cron("*/15 9-17 * * 1-5")
        self.assertTrue(c.matches(dt.datetime(2026, 12, 21, 9, 30)))  # a Monday
        self.assertFalse(c.matches(dt.datetime(2026, 12, 20, 9, 30)))  # a Sunday
        self.assertFalse(c.matches(dt.datetime(2026, 12, 21, 9, 31)))
        self.assertEqual(Cron("0 8 * * *").next_after(dt.datetime(2026, 12, 21, 9, 0)),
                         dt.datetime(2026, 12, 22, 8, 0))

    def test_sunday_is_0_and_7(self):
        self.assertTrue(Cron("0 0 * * 7").matches(dt.datetime(2026, 12, 20, 0, 0)))
        self.assertTrue(Cron("0 0 * * 0").matches(dt.datetime(2026, 12, 20, 0, 0)))


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.store = tempfile.mktemp(suffix=".json")

    def run_with(self, code: str, then):
        async def go():
            events = []
            bus = Bus("mtest")
            mons = Monitors(bus, lambda p, s, t: events.append((p, s, t)), self.store)
            ns = {"asyncio": asyncio, **mons.api()}
            r = StepRunner(ns, None, on_source=mons.set_source)
            r.feed(code)
            r.finish()
            await r.wait()
            self.assertEqual(r.errors, [])
            await then(bus, mons, events)
            for m in list(mons.all):
                mons.stop(m)
            bus.close()
            return events
        return asyncio.run(go())

    def test_on_topic_with_state_and_names(self):
        code = ('@on("controls/touch")\nasync def count(m, _s={"n": 0}):\n    _s["n"] += 1\n'
                '    if _s["n"] == 2:\n        wake("two touches")\n    else:\n        note("one")\n')

        async def then(bus, mons, events):
            await asyncio.sleep(0.05)
            for _ in range(2):
                bus.publish("controls/touch", {"kind": "tap"}, kind="event")
                await asyncio.sleep(0.05)
            self.assertIn('@on("controls/touch")', json.load(open(self.store))["count"])
        events = self.run_with(code, then)
        self.assertEqual(events, [("low", "count", "one"), ("high", "count", "two touches")])

    def test_what_the_control_page_is_shown(self):
        async def then(bus, mons, events):
            mons.builtin = {"base"}
            for i in range(3):
                bus.publish("t/x", {"i": i}, kind="event")
                await asyncio.sleep(0.02)
            await asyncio.sleep(0.2)
            base, mine = mons.shown({"mine": "tell me about x"})
            self.assertEqual((base["builtin"], base["code"], base["wish"]), (True, "", ""))
            self.assertEqual((mine["builtin"], mine["wish"], mine["kind"], mine["errors"]), (False, "tell me about x", "on", 0))
            self.assertIn("async def mine", mine["code"])
            self.assertEqual(mine["acted"], 1)  # it ran three times and spoke up once
            self.assertEqual([m["name"] for m in mons.listing()], ["mine"])
        self.run_with('@on("t/x")\nasync def base(m): pass\n@on("t/x")\nasync def mine(m):\n    if m.data["i"] == 1: wake("one")\n', then)

    def test_what_is_called_or_typed_is_marked_as_meant_for_the_lamp(self):
        async def then(bus, mons, events):
            mons.builtin = set()
            for d in ({"text": "hello", "finished": True}, {"text": "hello", "finished": True, "called": True}):
                bus.publish("voice/heard", d, kind="event")
                await asyncio.sleep(0.05)
            texts = [t for p, s, t in events]
            self.assertEqual(texts[0], '"hello"')
            self.assertEqual(texts[1], '"hello" (to you)')
        self.run_with(DEFAULT_MONITORS["heard"], then)

    def test_the_brain_reads_what_it_stopped(self):
        async def then(bus, mons, events):
            mons.api()["stop"]("one")
            self.assertEqual(events[-1], ("low", "stopped", "one (still running for people: two)"))
        self.run_with('@on("t/x")\nasync def one(m): pass\n@on("t/x")\nasync def two(m): pass\n', then)

    def test_after_fires_once_and_is_saved_as_a_time(self):
        code = '@after(0.2)\nasync def tea():\n    wake("tea is ready")\n'

        async def then(bus, mons, events):
            saved = json.load(open(self.store))["tea"]
            self.assertTrue(saved.startswith('@at("20'), saved)
            await asyncio.sleep(0.4)
            self.assertNotIn("tea", mons.all)
        events = self.run_with(code, then)
        self.assertEqual(events, [("high", "tea", "tea is ready")])

    def test_errors_are_told_once(self):
        code = '@every(0.05)\nasync def broken():\n    1 / 0\n'

        async def then(bus, mons, events):
            await asyncio.sleep(0.3)
        events = self.run_with(code, then)
        self.assertEqual(len(events), 1)
        self.assertIn("ZeroDivisionError", events[0][2])


class ContextTests(unittest.TestCase):
    def test_append_only_and_alternation(self):
        ctx = Context("static", Memory(tempfile.mktemp()))
        system = ctx.system
        ctx.add_user("a")
        ctx.add_user("b")
        ctx.add_assistant("pass")
        self.assertEqual(ctx.messages, [{"role": "user", "content": "a\nb"},
                                        {"role": "assistant", "content": "pass"}])
        self.assertIs(ctx.system, system)  # frozen between compactions

    def test_a_long_manual_is_no_reason_to_compact(self):
        ctx = Context("x" * 30000, Memory(tempfile.mktemp()), compact_at=6000)
        ctx.add_user("hello")
        ctx.add_assistant("pass")
        self.assertFalse(ctx.needs_compaction(True))
        for _ in range(4):
            ctx.add_user("a" * 1000)
            ctx.add_assistant("pass")
        self.assertTrue(ctx.needs_compaction(True))
        self.assertFalse(ctx.needs_compaction(False))

    def test_memory_ops(self):
        m = Memory(tempfile.mktemp())
        m.apply([{"op": "add", "text": "likes jazz"}, {"op": "add", "text": "name is Tung"}])
        m.apply([{"op": "update", "id": 1, "text": "likes jazz and lo-fi"}, {"op": "delete", "id": 2}])
        self.assertEqual([i["text"] for i in m.items], ["likes jazz and lo-fi"])

    def test_what_is_said_during_a_digest_is_kept(self):
        class Slow:
            async def complete(self, system, messages, max_tokens=0):
                ctx.add_user("said meanwhile")
                ctx.add_assistant("reply meanwhile")
                return '{"ops": [{"op": "add", "text": "likes tea"}], "summary": "s"}'
        ctx = Context("p", Memory(tempfile.mktemp()))
        for i in range(4):
            ctx.add_user(f"u{i}")
            ctx.add_assistant(f"a{i}")
        asyncio.run(ctx.compact(Slow(), ""))
        self.assertEqual([m["content"] for m in ctx.messages], ["u3", "a3", "said meanwhile", "reply meanwhile"])
        self.assertEqual(ctx.memory.items[0]["text"], "likes tea")

    def test_a_useless_answer_loses_nothing(self):
        class Bad:
            async def complete(self, *a, **k):
                return "sorry"
        ctx = Context("p", Memory(tempfile.mktemp()))
        ctx.add_user("important")
        with self.assertRaises(ValueError):
            asyncio.run(ctx.compact(Bad(), ""))
        self.assertEqual(len(ctx.messages), 1)


if __name__ == "__main__":
    unittest.main()
