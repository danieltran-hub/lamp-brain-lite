"""What happens to a wrong command, and to the conversation over a restart."""

import asyncio
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from bus import Bus  # noqa: E402
from context import Context, Memory  # noqa: E402
from robot import Robot  # noqa: E402
from slow import SlowBrain  # noqa: E402
from steps import StepRunner  # noqa: E402


async def run(code, ns=None, robot=None):
    r = StepRunner(ns or {}, robot)
    r.feed(code)
    r.finish()
    await r.wait()
    return r


class WrongTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="wr", dir="/tmp")
        self.bus, self.told = Bus("wrongtest", self.root), []
        self.robot = Robot(self.bus, lambda *a: self.told.append(a), run_dir=self.root)

    def tearDown(self):
        self.bus.close()

    async def test_awaiting_what_is_already_done_is_fine(self):
        r = await run("x = await f()\ny = await g()\nprint(x, y)\n", {"f": lambda: None, "g": lambda: asyncio.sleep(0, 5)})
        self.assertEqual((r.errors, r.printed), ([], ["None 5"]))

    async def test_words_instead_of_code_are_reported_as_unheard(self):
        for words in ("Okay, I'm ready.", "The sky turns soft and dim,\nShadows stretch across the floor."):
            self.assertIn("nobody heard that", (await run(words)).errors[0])
        self.assertIn("SyntaxError", (await run("robot.light('blue'")).errors[0])

    async def test_publishing_to_nobody_is_an_error(self):
        with self.assertRaises(ValueError):
            self.robot.publish("light/efect", {"effect": "spin"})
        sub = self.bus.subscribe("light/effect")
        self.robot.publish("light/effect", {"effect": "spin"})
        self.assertEqual((await sub.recv(timeout=2)).data, {"effect": "spin"})

    async def test_a_move_the_body_refuses_comes_back_to_the_brain(self):
        for why, told in (("dropped: a move this body cannot play: frame 6 is too far", 1), ("dropped: busy, conversation", 0)):
            self.told.clear()
            sink = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            sink.bind(f"{self.root}/{told}.sock")
            self.robot.mood_sock = f"{self.root}/{told}.sock"
            self.robot.moves = 0
            end = self.robot.move({"left": 10})
            await asyncio.sleep(0.05)
            sink.close()
            self.bus.publish("body/gesture", {"name": "nod", "state": "over"}, kind="event")
            self.bus.publish("body/gesture", {"name": "brain-1", "state": "dropped", "why": why}, kind="event")
            self.assertEqual(await asyncio.wait_for(end, 3), "dropped")
            self.assertEqual(len(self.told), told)

    async def test_a_second_movement_waits_and_only_the_newest_does(self):
        self.robot.mood_sock = f"{self.root}/mood.sock"
        sink = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sink.bind(self.robot.mood_sock)
        sink.setblocking(False)
        self.robot.ends.listen("body/gesture")
        a, b, c = self.robot.gesture("nod"), self.robot.gesture("shy"), self.robot.move({"right": 20})
        await asyncio.sleep(0.05)
        self.assertEqual(json.loads(sink.recv(9999))["gesture"], "nod")
        with self.assertRaises(BlockingIOError):
            sink.recv(9999)
        self.bus.publish("body/gesture", {"name": "nod", "state": "over"}, kind="event")
        await asyncio.sleep(0.05)
        move = json.loads(sink.recv(65536))["move"]
        self.assertGreater(max(f[2] for f in move["frames"]), 200)
        self.bus.publish("body/gesture", {"name": move["name"], "state": "over"}, kind="event")
        self.assertEqual([await asyncio.wait_for(x, 2) for x in (a, b, c)], ["over", "skipped", "over"])
        sink.close()

    async def test_an_invented_gesture_does_not_cost_the_reply(self):
        r = await run('robot.gesture("dreaming")\nprint("went on")\n', {"robot": self.robot})
        self.assertEqual((r.errors, r.printed, self.told[0][0]), ([], ["went on"], "low"))
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sink:
            sink.bind(self.robot.mood_sock)
            self.robot.gesture("thinking")
            await asyncio.sleep(0.05)
            self.assertEqual(json.loads(sink.recv(9999))["gesture"], "curious")

    async def test_the_same_job_is_not_given_twice(self):
        slow, asked = SlowBrain(self.bus, self.robot.emit), self.bus.subscribe("slow/ask")
        jobs = [slow.ask("Find the fans", then="x"), slow.ask("Find the  fans", then="x"), slow.ask("Find a chair")]
        await asyncio.sleep(0.1)
        self.assertEqual(asked.queue.qsize(), 2)
        for j in jobs:
            j.cancel()

    async def test_the_head_keeps_moving_while_words_go_on(self):
        sink = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        sink.bind(self.robot.mood_sock)
        sink.setblocking(False)
        say = self.robot.say("A long, long story.")  # nobody answers: it goes on
        await asyncio.sleep(1.8)
        self.assertEqual(json.loads(sink.recv(65536))["move"]["name"], "sway")
        say.cancel()
        self.robot.body.cancel()
        sink.close()

    def test_the_conversation_outlives_a_restart(self):
        def ctx():
            return Context("manual", Memory(f"{self.root}/memory.json"), store=f"{self.root}/messages.json")
        a = ctx()
        a.add_user("tell a story")
        a.add_assistant('await robot.say("Luna the cat")')
        a.add_user("not answered yet")
        self.assertEqual(ctx().messages, a.messages[:2])
        Path(f"{self.root}/messages.json").write_text("[{")
        self.assertEqual(ctx().messages, [])


if __name__ == "__main__":
    unittest.main()
