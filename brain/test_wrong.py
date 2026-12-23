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
        self.assertIn("SyntaxError", (await run("robot.light('blue")).errors[0])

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

    async def test_a_saved_default_is_renewed_unless_it_was_changed(self):
        from brain import Brain
        from defaults import DEFAULT_MONITORS, FORMER
        old = FORMER["moment"][0]
        for saved, now in ((old, DEFAULT_MONITORS["moment"]), (old.replace("a free", "a rare"), old.replace("a free", "a rare"))):
            with tempfile.TemporaryDirectory(dir="/tmp") as state:
                b = Brain({"BRAIN_STATE": state, "ANTHROPIC_API_KEY": "x", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_BASE_MODEL": "x"})
                b.monitors.saved_sources = lambda saved=saved: {"moment": saved}
                got = {}

                async def install(src):
                    got[src] = True
                    return []
                b.install = install
                await b.load_kernel()
                self.assertIn(now, got)
                self.assertEqual(sum("life/moment" in s for s in got), 1)
                b.bus.close()

    async def test_a_free_moment_brings_the_poses_of_the_feeling(self):
        from defaults import DEFAULT_MONITORS
        from monitors import Monitors
        woke = []
        monitors = Monitors(self.bus, lambda *a: woke.append(a), f"{self.root}/monitors.json")
        ns = {"robot": self.robot} | monitors.api()
        exec(DEFAULT_MONITORS["moment"], ns)  # noqa: S102
        await asyncio.sleep(0.3)
        for mood in ("lively, content", "low on energy, curious, sleepy"):
            self.bus.publish("life/moment", {"reason": "nothing", "mood": mood, "someone": True}, kind="event")
            await asyncio.sleep(0.2)
        self.assertEqual(len(woke), 2, woke)
        self.assertIn("tall, proud, hips, shimmy, crouch and no others", str(woke[0]))
        self.assertIn("droop, small, crouch and no others", str(woke[1]))

    async def test_a_day_of_moves_needs_few_names(self):
        names = []
        self.robot._act = lambda name, what, **_: names.append((name, what["move"]["name"]))
        for n in range(500):
            self.robot.move({"left": n % 60 + 5})
        self.assertLessEqual(len(set(names)), 8)  # the body takes 64 until it restarts, and refuses every other after that
        self.assertTrue(all(a != b for a, b in zip(names, names[1:])))

    async def test_only_its_own_time_goes_at_its_own_pace(self):
        self.bus.publish("life/state", {"energy": 0.1, "sleepy": 0.5}, kind="latest")
        sent = []
        self.robot._act = lambda name, what, **_: sent.append(len(what["move"]["frames"]))
        for self.robot.unprompted in (False, True):
            self.robot.move({"left": 60, "hold": 1})
        self.assertGreater(sent[1], sent[0] * 1.4)

    async def test_words_wait_for_the_move_they_go_with(self):
        self.robot.mood_sock = f"{self.root}/mood.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sink:
            sink.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 18)
            sink.bind(self.robot.mood_sock)
            sink.setblocking(False)
            self.robot.ends.listen("body/gesture")
            said = []

            async def speak(speech):
                said.append(await speech.text())
                return "spoken"
            self.robot._say_stream = speak
            await asyncio.sleep(0.25)
            a, one = self.robot.move("tall"), self.robot.say("tall")
            b, two = self.robot.move("droop"), self.robot.say("droop")
            c, three = self.robot.move("small"), self.robot.say("small")
            for n in range(1, 4):
                await asyncio.sleep(0.05)
                self.assertEqual(said, ["tall", "droop", "small"][:n])
                self.bus.publish("body/gesture", {"name": json.loads(sink.recv(65536))["move"]["name"], "state": "over"}, kind="event")
            self.assertEqual([await asyncio.wait_for(x, 2) for x in (a, b, c, one, two, three)], ["over"] * 3 + ["spoken"] * 3)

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

    async def test_in_its_own_time_every_movement_gets_its_turn_until_it_is_cut_short(self):
        self.robot.mood_sock = f"{self.root}/mood.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sink:
            sink.bind(self.robot.mood_sock)
            sink.setblocking(False)
            self.robot.ends.listen("body/gesture")
            self.robot.unprompted = True
            a, b, c, d = (self.robot.move({"right": n}) for n in (10, 20, 30, 40))
            for n in (10, 20):
                await asyncio.sleep(0.05)
                move = json.loads(sink.recv(65536))["move"]
                self.assertEqual(max(f[2] for f in move["frames"]), round(n * 4096 / 360))
                if n == 20:  # a person speaks: what was still to come is off
                    self.robot.hush()
                self.bus.publish("body/gesture", {"name": move["name"], "state": "over"}, kind="event")
            self.assertEqual([await asyncio.wait_for(x, 2) for x in (a, b, c, d)], ["over", "over", "skipped", "skipped"])

    async def test_hips_is_a_gesture_and_a_long_move_goes_in_parts(self):
        self.robot.mood_sock = f"{self.root}/mood.sock"
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sink:
            sink.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 18)
            sink.bind(self.robot.mood_sock)
            sink.setblocking(False)
            self.robot.ends.listen("body/gesture")
            self.bus.publish("body/gesture", {"name": "-"}, kind="event")
            await asyncio.sleep(0.25)  # the bus has found the listener
            story = [{"pose": p, "right": n} for p, n in (("tall", 60), ("crouch", 80), ("recoil", 0), ("aside_right", 60), ("small", 0), ("tall", 90))]
            for start, count in ((lambda: self.robot.gesture("hips"), 1), (lambda: self.robot.dance("shimmy"), 1), (lambda: self.robot.move(*story), 3)):
                end = start()
                for _ in range(count):
                    await asyncio.sleep(0.05)
                    move = json.loads(sink.recv(65536))["move"]
                    self.bus.publish("body/gesture", {"name": move["name"], "state": "over"}, kind="event")
                self.assertEqual(await asyncio.wait_for(end, 2), "over")
        self.assertEqual(self.told, [])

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
