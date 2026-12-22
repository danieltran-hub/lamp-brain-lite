"""Tests for the slow brain's bridge, against a scripted Hermes."""

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent / "io")]
os.environ.setdefault("PAI_BUS_ROOT", tempfile.mkdtemp(prefix="lbs", dir="/tmp"))

import slow_io  # noqa: E402
from bus import Bus  # noqa: E402


class FakeHermes:
    """Runs whose events the test feeds."""

    def __init__(self):
        self.calls, self.queues, self.steerable = [], {}, True

    async def call(self, method, path, body=None):
        self.calls.append((method, path, body))
        if path == "/v1/runs":
            run = f"run_{len(self.queues) + 1}"
            self.queues[run] = asyncio.Queue()
            return {"run_id": run}
        if path.endswith("/steer") and not self.steerable:
            raise slow_io.HermesError(409, "finishing")
        return {}

    async def events(self, run):
        if run not in self.queues:
            raise slow_io.HermesError(404, "no such run")
        while True:
            yield await self.queues[run].get()

    async def say(self, run, **event):
        while run not in self.queues:
            await asyncio.sleep(0.01)
        self.queues[run].put_nowait(event)


class SlowTests(unittest.TestCase):
    def go(self, test):
        async def run():
            slow_io.log = lambda *a: None
            slow_io.UPDATE_EVERY_S = 0
            bus, hermes = Bus("slowt"), FakeHermes()
            state = Path(tempfile.mkdtemp())
            slow = slow_io.Slow(bus, hermes, state)
            subs = {t: bus.subscribe(f"slow/{t}") for t in ("update", "result", "accepted")}
            task = asyncio.ensure_future(slow.run())
            await asyncio.sleep(0.05)
            try:
                await asyncio.wait_for(test(bus, hermes, slow, subs, state), 8)
            finally:
                task.cancel()
                bus.close()
        asyncio.run(run())

    def ask(self, bus, **d):
        bus.publish("slow/ask", d, kind="event")

    def test_a_job_from_asking_to_acknowledged_result(self):
        async def t(bus, hermes, slow, subs, state):
            slow_io.RESEND_S = 0.1
            self.ask(bus, id="a1", task="find fans", then="tell Sam")
            self.assertEqual((await subs["accepted"].recv(2)).data["id"], "a1")
            await hermes.say("run_1", event="tool.started", tool="web_search", preview="quiet fans")
            up = (await subs["update"].recv(2)).data
            self.assertIn("web_search", up["text"])
            await hermes.say("run_1", event="run.completed", output="Buy the small one.")
            first, again = [(await subs["result"].recv(4)).data for _ in range(2)]
            self.assertEqual((first["status"], first["text"], first["then"]), ("done", "Buy the small one.", "tell Sam"))
            self.assertEqual(again["id"], "a1")  # not acknowledged: said again
            bus.publish("slow/ack", {"id": "a1"}, kind="event")
            await asyncio.sleep(0.2)
            self.assertTrue(slow.jobs[0]["acked"])
            slow_io.RESEND_S = 15
        self.go(t)

    def test_steering_reaches_the_run_or_becomes_a_further_turn(self):
        async def t(bus, hermes, slow, subs, state):
            self.ask(bus, id="a2", task="plan a trip")
            await hermes.say("run_1", event="tool.started", tool="x")
            await subs["update"].recv(2)
            bus.publish("slow/steer", {"text": "by train"}, kind="event")
            await subs["update"].recv(2)
            self.assertIn(("POST", "/v1/runs/run_1/steer", {"text": "by train"}), hermes.calls)
            hermes.steerable = False  # it is just finishing
            bus.publish("slow/steer", {"id": "a2", "text": "under 100 dollars"}, kind="event")
            await asyncio.sleep(0.2)
            await hermes.say("run_1", event="run.completed", output="first")
            await hermes.say("run_2", event="run.completed", output="second")
            self.assertEqual((await subs["result"].recv(3)).data["text"], "second")
            self.assertEqual([c[2]["input"] for c in hermes.calls if c[1] == "/v1/runs"], ["plan a trip", "under 100 dollars"])
        self.go(t)

    def test_stopping_and_the_next_in_line(self):
        async def t(bus, hermes, slow, subs, state):
            self.ask(bus, id="b1", task="one")
            self.ask(bus, id="b2", task="two")
            await hermes.say("run_1", event="tool.started", tool="x")
            await subs["update"].recv(2)
            bus.publish("slow/stop", {}, kind="event")
            await asyncio.sleep(0.1)
            await hermes.say("run_1", event="run.cancelled")
            await hermes.say("run_2", event="run.completed", output="two done")
            r = (await subs["result"].recv(3)).data
            self.assertEqual((r["id"], r["text"]), ("b2", "two done"))  # the stopped one says nothing
        self.go(t)

    def test_risky_commands_are_refused(self):
        async def t(bus, hermes, slow, subs, state):
            self.ask(bus, id="c1", task="x")
            await hermes.say("run_1", event="approval.request", request_id="r9", command="rm -rf /")
            await subs["update"].recv(2)
            self.assertIn(("POST", "/v1/runs/run_1/approval", {"choice": "deny", "request_id": "r9"}), hermes.calls)
        self.go(t)

    def test_a_restart_in_the_middle_is_told_not_repeated(self):
        async def t(bus, hermes, slow, subs, state):
            other = Path(tempfile.mkdtemp())
            (other / "jobs.json").write_text(json.dumps({"session": "s", "jobs": [
                {"id": "d1", "task": "x", "then": "", "status": "running", "run": "run_gone", "asked": 1, "started": 1e12}]}))
            again = slow_io.Slow(bus, hermes, other)
            task = asyncio.ensure_future(again.worker())
            r = (await subs["result"].recv(3)).data
            task.cancel()
            self.assertEqual(r["status"], "failed")
            self.assertIn("restarted", r["text"])
            self.assertFalse([c for c in hermes.calls if c[1] == "/v1/runs"])
        self.go(t)


if __name__ == "__main__":
    unittest.main()
