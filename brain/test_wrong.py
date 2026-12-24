"""What happens to a wrong command, and to the conversation over a restart."""

import asyncio
import json
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
from bus import Bus  # noqa: E402
from context import Context, Memory  # noqa: E402
from dances import Dances  # noqa: E402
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

    async def test_built_in_monitors_are_never_saved_and_a_stopped_one_stays_stopped(self):
        from defaults import DEFAULT_MONITORS
        mine = '@every(3600)\nasync def air():\n    note("air")'
        with tempfile.TemporaryDirectory(dir="/tmp") as state:
            saved, offered = Path(state) / "monitors.json", Path(state) / "defaults_offered.json"
            # as a lamp has it from before: an old copy, ones that are gone, "touched" stopped, and one a person asked for
            saved.write_text(json.dumps({"heard": "old", "moment": "old", "slow_result": "old", "other_lamps": "old", "slow_update": "old", "presence": "old", "reminders": "old", "air": mine}))
            offered.write_text(json.dumps([*DEFAULT_MONITORS, "presence", "reminders"]))

            async def start():
                b = Brain({"BRAIN_STATE": state, "ANTHROPIC_API_KEY": "x", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_BASE_MODEL": "x"})
                await b.load_kernel()
                return b

            async def end(b):
                for m in b.monitors.all.values():
                    m.task.cancel()
                b.bus.close()
            with mock.patch("brain.Bus", lambda name, *_: Bus(name, self.root)):
                from brain import Brain
                b = await start()
                self.assertEqual(set(b.monitors.all), set(DEFAULT_MONITORS) - {"touched"} | {"air"})
                self.assertEqual(b.monitors.all["slow_result"].source.strip(), DEFAULT_MONITORS["slow_result"].strip())
                self.assertEqual((set(json.loads(saved.read_text())), offered.exists()), ({"touched", "air"}, False))
                self.assertIn("built-in monitors: heard", b.kernel_state())
                self.assertNotIn("async def heard", b.kernel_state())
                self.assertIn("async def air", b.kernel_state())
                b.stop_any("moment")
                await end(b)
                b = await start()
                self.assertEqual(set(b.monitors.all), set(DEFAULT_MONITORS) - {"touched", "moment"} | {"air"})
                await end(b)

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

    def brain(self, *replies):
        """The real brain, its model's replies given."""
        from brain import Brain
        with mock.patch("brain.Bus", lambda name, *_: Bus(name, self.root)):
            b = Brain({"BRAIN_STATE": tempfile.mkdtemp(prefix="wb", dir="/tmp"), "ANTHROPIC_API_KEY": "x", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_BASE_MODEL": "x"})
        self.addCleanup(b.bus.close)
        left = list(replies)

        async def stream(*_, **__):
            yield left.pop(0)
        b.llm.stream = stream
        return b

    async def test_its_own_hearing_is_not_something_in_the_background(self):
        from defaults import DEFAULT_MONITORS
        b, lines = self.brain(), []
        b.running.watch_over(asyncio.get_running_loop())
        try:
            self.assertEqual(await b.install(DEFAULT_MONITORS["heard"]), [])
            b.monitors.emit = lambda prio, src, text: lines.append((list(b.running.tasks.values()), b._line(src, text, 0)))
            m = b.monitors.all["heard"]
            from types import SimpleNamespace
            await asyncio.create_task(b.monitors._call(m, SimpleNamespace(data={"finished": True, "text": "change the color"}, topic="voice/heard")))
        finally:
            asyncio.get_running_loop().set_task_factory(None)
            b.monitors.all["heard"].task.cancel()
        self.assertEqual(len(lines), 1, m.last_error)
        self.assertEqual(lines[0][0], [])
        self.assertNotIn("background", lines[0][1])

    async def test_an_error_before_the_answer_asks_for_the_answer(self):
        for code, asked in (("nothing_like_it()\nawait robot.say('Done.')\n", True), ("await robot.say('Done.')\nnothing_like_it()\n", False)):
            b, told = self.brain(code), []
            b.emit = b.robot.emit = lambda *a: told.append(a[2])

            async def speak(speech, at=None):
                await speech.text()
                return "spoken"
            b.robot._say_stream = speak
            await b.take_turn(['[Wed 23 Dec 14:23:09 heard] "make it blue"'], 0.0, {"heard"})
            self.assertIn("NameError", str(told))
            self.assertEqual("they are waiting" in str(told), asked, told)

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

            async def speak(speech, at=None):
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

    async def test_the_viral_dance_is_danced_once_and_without_its_song_it_is_a_shimmy(self):
        dances, did = Dances(self.robot), []
        self.robot.gesture = lambda name: did.append(name) or asyncio.ensure_future(asyncio.sleep(0.01, "over"))
        with tempfile.TemporaryDirectory() as empty, mock.patch("dances.DEMO", Path(empty)):
            first, second = dances.dance_529(), dances.dance_529()
            self.assertEqual((await first, await second, did, self.told[0][0]), ("over", "over", ["shimmy"], "low"))

    async def test_a_duet_whose_song_is_not_here_is_told_and_not_danced(self):  # with other lamps: test_invitations.py
        with tempfile.TemporaryDirectory() as empty, mock.patch("dances.DEMO", Path(empty)):
            self.assertEqual(await Dances(self.robot).invite("dance_duet"), 0)
        self.assertEqual(self.told[0][0], "high")

    async def test_a_show_runs_as_a_unit_of_its_own(self):
        asked, dances = [], Dances(self.robot)

        async def run(*command):
            asked.append(command[-8:])
            return mock.Mock(wait=lambda: asyncio.sleep(0, 0))
        dances.invitations.place = {"c0de": (1, 3)}.get
        with mock.patch("dances.asyncio.create_subprocess_exec", run), mock.patch.object(self.robot.bus, "has_listener", lambda _: True), \
                mock.patch.object(dances, "side", lambda: "left"):
            self.assertEqual(await dances.perform([{"dance_duet": True}], "c0de", 12.5, False), 0)
            self.assertEqual(asked[0][1:], ("/opt/lite/demo/duet.py", "12.5", "battle", "1", "3", "follow", "left"))
            self.assertEqual(await dances.perform([{"dance_duet": True}]), 0)  # no invitation: alone
        self.assertEqual(asked[1][3:], ("battle", "0", "1", "lead", "left"))

    async def test_switched_on_before_the_network_it_hears_and_is_ready_when_the_network_is_there(self):
        import brain as brain_module
        with tempfile.TemporaryDirectory(dir="/tmp") as state, mock.patch.object(brain_module, "Bus", lambda *a, **k: Bus("early", self.root)):
            b = brain_module.Brain({"BRAIN_STATE": state, "ANTHROPIC_API_KEY": "x", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_BASE_MODEL": "x"})
            warmed, loops = [], []

            async def warm(*_):
                warmed.append(len(warmed))
                if len(warmed) < 3:
                    raise socket.gaierror(-3, "Temporary failure in name resolution")

            async def loop():
                loops.append(len(warmed))
                await asyncio.sleep(60)
            sleep = asyncio.sleep
            with mock.patch.object(b.llm, "warm", warm), mock.patch.object(b, "event_loop", loop), \
                    mock.patch.object(brain_module.asyncio, "sleep", lambda s, *a: sleep(min(s, 0.01) if s == 2 else s, *a)):
                task = asyncio.ensure_future(b.run())
                for _ in range(300):
                    if len(warmed) >= 3:
                        break
                    await sleep(0.01)
                self.assertEqual((len(warmed), len(loops), task.done()), (3, 1, False))
                task.cancel()
            b.bus.close()

    async def test_a_brain_that_broke_off_does_not_stay_up(self):
        code = ("import asyncio, sys; sys.path.insert(0, sys.argv[1]); import brain\n"
                "async def broken(self): raise ValueError('gone')\n"
                "brain.Brain.run = broken; asyncio.run(brain.main())")
        env = {"PATH": "/usr/bin:/bin", "BRAIN_STATE": f"{self.root}/state", "PAI_BUS_ROOT": self.root, "BRAIN_ENV": "/dev/null",
               "ANTHROPIC_API_KEY": "x", "ANTHROPIC_BASE_URL": "http://127.0.0.1:9", "ANTHROPIC_BASE_MODEL": "x"}
        p = await asyncio.create_subprocess_exec(sys.executable, "-c", code, str(Path(__file__).parent), env=env, stdout=-1, stderr=-1)
        out, err = await asyncio.wait_for(p.communicate(), 20)
        self.assertEqual((p.returncode, b"broke off" in out + err), (1, True), (out + err)[-600:])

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
