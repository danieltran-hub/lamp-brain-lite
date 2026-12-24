"""Lamps inviting each other to do something at a certain time, over real messages on this machine; shows are pretended, the basic actions written down."""

import asyncio
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent / "io")]

import actions as acts  # noqa: E402
import dances  # noqa: E402
import invitations  # noqa: E402
import lamps_io  # noqa: E402
from bus import Bus  # noqa: E402
from robot import Robot  # noqa: E402
from test_lamps import free_ports  # noqa: E402

SHOW = [{"dance_duet": True}]
raw = lambda: time.clock_gettime(time.CLOCK_MONOTONIC_RAW)  # noqa: E731


class Lamp:
    def __init__(self, name, port, ports):
        root = tempfile.mkdtemp(prefix="lbi", dir="/tmp")
        self.name, self.events, self.shows, self.did = name, [], [], []
        self.net, self.bus = Bus("lamps", root), Bus("brain", root)
        self.io = lamps_io.Lamps(self.net, name, port, ",".join(f"127.0.0.1:{p}" for p in ports))
        self.dances = d = dances.Dances(Robot(self.bus, lambda *e: self.events.append(e)))
        self.lasts, self.ends, self.has, self.still = 0.4, 0, "v1", False
        self.halted = asyncio.Event()
        d.me, d.version, d._unit = lambda: name, lambda actions: self.has, self.unit
        halt = d.halt

        async def stop():
            if d.acting and not d.acting.done():
                await halt()
            self.halted.set()
        d.halt = stop
        r = d.robot
        r.sense = lambda topic, *_: {"still": self.still} if topic == "life/state" else {}
        r.say = lambda text, at=None: asyncio.ensure_future(self.say(text, at))
        for what in ("light", "gesture", "move"):
            setattr(r, what, lambda a, what=what: self.did.append((what, a, raw())) or asyncio.ensure_future(asyncio.sleep(0, "over")))

    async def say(self, text, at):
        await asyncio.sleep(max(0, at - raw()))
        self.did.append(("say", text, raw()))
        return "spoken"

    async def unit(self, program, start, *rest):
        self.shows.append((program, float(start), *rest))
        try:
            await asyncio.wait_for(self.halted.wait(), self.lasts)
            return 1
        except asyncio.TimeoutError:
            return self.ends

    def told(self):
        return " | ".join(e[2] for e in self.events)


class InvitationTests(unittest.IsolatedAsyncioTestCase):
    async def lamps(self, count):
        self.night = False

        async def synced():
            return True
        for p in (mock.patch.object(lamps_io, "log", lambda *a: None), mock.patch.object(invitations, "synced", synced), mock.patch("builtins.print"),
                  mock.patch.object(invitations.settings, "is_quiet", lambda *a: self.night), mock.patch.object(dances.Dances, "_spoken", lambda s: asyncio.sleep(0)),
                  mock.patch.object(invitations, "JOIN_S", 1.0), mock.patch.object(acts, "ready", lambda a: 6.0 if acts.show(a) else 0.5)):
            p.start()
            self.addCleanup(p.stop)
        ports = free_ports(count)
        lamps = [Lamp(f"lamp-{i}", port, ports) for i, port in enumerate(ports)]
        tasks = [asyncio.ensure_future(run()) for lamp in lamps for run in (lamp.io.run, lamp.dances.run)]

        async def end():
            for t in tasks + [i.task for x in lamps for i in x.dances.invitations.all.values() if i.task]:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            for lamp in lamps:
                lamp.net.close(), lamp.bus.close()
        self.addAsyncCleanup(end)
        await asyncio.sleep(0.3)
        return lamps

    async def test_a_set_of_actions_at_the_same_moment(self):
        lamps = await self.lamps(3)
        n = await lamps[0].dances.invite([{"light": "red", "say": "Merry Christmas!", "gesture": "happy"}, {"after": 0.4, "light": "green"}])
        self.assertEqual((n, [d for x in lamps for d in x.did if d[0] != "move"]), (3, []))  # agreed, at most getting up
        await asyncio.sleep(1.8)
        for x in lamps:
            x.did = sorted((d for d in x.did if d[0] in ("light", "say")), key=lambda d: (d[2] > x.did[0][2] + 0.7, d[0]))  # what begins together, by name
            self.assertEqual([d[1] for d in x.did], ["red", "Merry Christmas!", "green"])
        for i in range(3):
            when = [x.did[i][2] for x in lamps]
            self.assertLess(max(when) - min(when), 0.03)
        self.assertIn("your index is 0, num_participants=3", lamps[0].told())
        self.assertEqual({1, 2}, {int(x.told().split("your index is ")[1][0]) for x in lamps[1:]})
        self.assertEqual([x.dances.invitations.all for x in lamps], [{}] * 3)

    async def test_at_a_time_of_the_clock_and_called_off(self):
        a, b = await self.lamps(2)
        when = time.time() + 3
        self.assertEqual(await a.dances.invite({"light": "blue"}, at=3), 2)
        self.assertEqual(await a.dances.invite({"light": "red"}, at=3600), 2)
        self.assertEqual([len(x.dances.invitations.all) for x in (a, b)], [2, 2])
        self.assertEqual(await a.dances.invite({"light": "pink"}, at=3601), 0)  # it has something then
        self.assertIn("already", a.told())
        await asyncio.sleep(when - time.time() + 0.3)
        for x in (a, b):
            self.assertEqual([d[1] for d in x.did], ["blue"])
            self.assertLess(abs(x.did[0][2] - invitations.crystal(when)), 0.05)
        self.assertIn("on your schedule", b.told())
        self.assertEqual(a.dances.invitations.call_off(), 1)
        await asyncio.sleep(0.3)
        self.assertEqual([x.dances.invitations.all for x in (a, b)], [{}, {}])
        self.assertIn("lamp-0 called it off", b.told())

    async def test_a_show_for_two(self):
        a, b = await self.lamps(2)
        self.assertEqual(await a.dances._battle(""), "danced with lamp-1")
        self.assertEqual([x.shows[0][2:6] for x in (a, b)], [("battle", "0", "2", "lead"), ("battle", "1", "2", "follow")])
        self.assertLess(abs(a.shows[0][1] - b.shows[0][1]), 0.002)
        self.assertEqual(await a.dances.invite("dance_529", to="Lamp 1"), 2)
        await asyncio.sleep(0.3)
        self.assertEqual([(x.shows[1][0], x.shows[1][2]) for x in (a, b)], [("dance.py", "lead"), ("dance.py", "follow")])

    async def test_both_ask_at_once_and_it_is_done_once(self):
        for apart in (0, 0.01, 0.3):
            a, b = await self.lamps(2)
            first = asyncio.ensure_future(a.dances._battle(""))
            await asyncio.sleep(apart)
            self.assertEqual(await asyncio.gather(first, b.dances._battle("")), ["danced with lamp-1", "danced with lamp-0"])
            self.assertEqual((len(a.shows), len(b.shows)), (1, 1))
            self.assertEqual({a.shows[0][5], b.shows[0][5]}, {"lead", "follow"})
            await self.doAsyncCleanups()

    async def doAsyncCleanups(self):
        while self._cleanups:
            f, args, kw = self._cleanups.pop()
            r = f(*args, **kw)
            if asyncio.iscoroutine(r):
                await r

    def addAsyncCleanup(self, f, /, *a, **k):
        self._cleanups.append((f, a, k))

    async def test_who_cannot_says_why(self):
        a, b = await self.lamps(2)
        for change, why in ((lambda: setattr(b, "has", ""), "does not know"), (lambda: setattr(b, "has", "v2"), "another version"),
                            (lambda: (setattr(b, "has", "v1"), setattr(b.dances, "solo", True)), "dancing already"),
                            (lambda: (setattr(b.dances, "solo", False), setattr(b, "still", True)), "keep still"),
                            (lambda: (setattr(b, "still", False), setattr(self, "night", True)), "quiet hours")):
            change()
            a.events.clear()
            self.assertEqual(await a.dances._battle("lamp-1"), "no dance")
            self.assertIn(why, a.told())
        self.assertEqual((a.shows, b.shows), ([], []))

    async def test_a_message_that_breaks_it_is_not_the_end_of_listening(self):
        a, b = await self.lamps(2)
        with mock.patch.object(b.dances.invitations, "heard", mock.AsyncMock(side_effect=KeyError("x"))):
            self.assertEqual(await a.dances.invite({"light": "red"}), 0)
        self.assertEqual(await a.dances.invite({"light": "red"}), 2)

    async def test_nobody_there(self):
        a, = await self.lamps(1)
        self.assertEqual(await a.dances.invite({"light": "red"}), 0)
        self.assertEqual(a.events[0][0], "high")
        self.assertIn("did not answer", a.told())
        self.assertEqual((a.did, a.dances.invitations.place("c0de")), ([], None))

    async def test_keeping_still_it_leaves_out_the_moves(self):
        a, b = await self.lamps(2)
        b.still = True
        self.assertEqual(await a.dances.invite({"gesture": "happy", "say": "Hi!"}, to="lamp-1"), 2)
        await asyncio.sleep(1)
        self.assertEqual(({d[0] for d in a.did}, {d[0] for d in b.did}), ({"move", "gesture", "say"}, {"say"}))
        self.assertEqual(await a.dances.invite({"gesture": "happy"}, to="lamp-1"), 0)

    async def test_who_gets_no_index_stays_out(self):
        a, b = await self.lamps(2)
        with mock.patch.object(a.dances.invitations, "heard", lambda d: asyncio.sleep(0)):  # the yes is lost
            self.assertEqual(await a.dances.invite({"light": "red"}), 0)
            await asyncio.sleep(2.5)
        self.assertEqual((a.did, b.did, b.dances.invitations.all), ([], [], {}))

    async def test_clocks_apart(self):
        a, b = await self.lamps(2)
        put = b.io.put
        with mock.patch.object(b.io, "put", lambda what, *to: put(what | {"at": time.time() + 3}, *to)):
            self.assertEqual(await a.dances.invite({"light": "red"}), 0)
        self.assertIn("clock", a.told())

    async def test_more_than_there_is_room_for(self):
        with mock.patch.object(invitations, "MOST", 2):
            lamps = await self.lamps(3)
            self.assertEqual(await lamps[0].dances.invite({"light": "red"}), 2)
            await asyncio.sleep(1)
            self.assertEqual(sorted(len(x.did) for x in lamps), [0, 1, 1])

    async def test_one_of_two_that_breaks_off_ends_it_and_of_three_only_the_one_who_asked(self):
        for count, who, stopped in ((2, 0, 1), (2, 1, 1), (3, 1, 0), (3, 0, 2)):
            lamps = await self.lamps(count)
            lamps[who].ends = 1
            for x in lamps:
                x.lasts = 0.3 if x is lamps[who] else 1.5
            await lamps[0].dances._battle("")
            await asyncio.sleep(0.6)
            self.assertEqual(sum(x.halted.is_set() for x in lamps), stopped, (count, who))
            await self.doAsyncCleanups()

    async def test_a_reply_that_is_cut_does_not_lose_the_dance(self):
        a, b = await self.lamps(2)
        a.lasts = b.lasts = 1.5
        reply = asyncio.ensure_future(a.dances._battle(""))
        await asyncio.sleep(1.5)
        reply.cancel()
        await asyncio.sleep(0.05)
        self.assertTrue(a.dances.invitations.busy())
        self.assertEqual(await a.dances.invite("dance_duet"), 0)  # not a second one beside it
        await asyncio.sleep(1)
        self.assertEqual((len(a.shows), a.dances.invitations.all), (1, {}))
        self.assertIn("done to the end", a.told())

    async def test_a_person_who_speaks_ends_it(self):
        a, b = await self.lamps(2)
        words = []
        for x in (a, b):
            x.dances.robot.say = lambda text, at=None: words.append(asyncio.ensure_future(asyncio.sleep(30, "spoken"))) or words[-1]
        self.assertEqual(await a.dances.invite([{"say": "Hello there."}, {"after": 1.5, "light": "blue"}]), 2)
        await asyncio.sleep(0.8)
        for w in words:  # as robot.hush() does
            w.cancel()
        await asyncio.sleep(1.5)
        self.assertEqual((a.did, b.did), ([], []))

    async def test_what_is_no_action_is_refused_whoever_sends_it(self):
        a, b = await self.lamps(2)
        for actions in ({"run": "import os"}, {"say": "x" * 201}, {"gesture": "explode"}, {"say": "hi", "after": 1e9}, "robot.say('hi')", None, [], [{}], {"say": ["a"]},
                        {"move": {"wings": 5}}, {"light": "gold"}, {"dance_529": True, "say": "hi"}, [{"light": ["red"]}], {"light": {}}, 5):
            with self.assertRaises(ValueError):  # its own brain hears at once what is wrong
                a.dances.invite(actions)
            await b.dances.invitations.heard({"from": "lamp-x", "late": 0.01, "data": {"act": "invite", "code": "c0de", "version": "v1", "start": time.time() + 12, "actions": actions}})
            self.assertEqual(b.dances.invitations.all, {})
        await b.dances.invitations.heard({"from": "lamp-x", "late": 0.01, "data": {"act": "invite", "code": "c0de", "version": "v1", "actions": [{"light": "red"}]}})
        self.assertEqual((b.dances.invitations.all, b.did), ({}, []))

    async def test_a_brain_is_not_woken_by_it(self):
        a, b = await self.lamps(2)
        heard = b.bus.subscribe("lamps/heard")
        await asyncio.sleep(0.25)
        await a.dances.invite({"light": "red"})
        self.assertEqual(heard.queue.qsize(), 0)

    def test_times(self):
        noon = time.mktime((2026, 12, 24, 12, 0, 0, 0, 0, -1))
        clock = lambda at: time.strftime("%d %H:%M:%S", time.localtime(acts.moment(at, noon)))  # noqa: E731
        self.assertEqual([clock(t) for t in ("15:00", "15:00:30", "3 pm", "3:20pm", "11:59", "12 am", 90)],
                         ["24 15:00:00", "24 15:00:30", "24 15:00:00", "24 15:20:00", "25 11:59:00", "25 00:00:00", "24 12:01:30"])
        self.assertIsNone(acts.moment(None))
        for bad in ("soon", "25:00", "15", "12:75", -5, 1e6):
            with self.assertRaises(ValueError):
                acts.moment(bad, noon)

    async def test_what_another_lamp_says_in_it_is_not_a_person_speaking(self):
        a, = await self.lamps(1)
        d = a.dances
        d.said = acts.words([{"say": "Merry Christmas, everyone!"}])
        self.assertFalse(d.is_a_lamp('"Merry Christmas."'))  # nothing is going on
        d.acting = asyncio.ensure_future(asyncio.sleep(5))
        for text, lamp in (('"Merry Christmas." (to you)', True), ('"Christmas everyone"', True), ('"Stop."', False), ('"Merry Christmas, stop!"', False), ('"What time is it?"', False)):
            self.assertEqual(d.is_a_lamp(text), lamp, text)
        d.acting.cancel()

    def test_the_dance_gives_each_index_its_role(self):
        sys.path.insert(0, str(HERE.parent / "demo"))
        import duet
        rows = {n: [duet.role(i, n) for i in range(n)] for n in (2, 3, 4)}
        L, R = ("left", "left"), ("right", "right")
        self.assertEqual(rows[2], [(*L, True), (*R, True)])
        self.assertEqual(rows[3], [(*L, True), (*R, True), ("left", "right", False)])
        self.assertEqual(rows[4], [(*L, True), (*R, True), (*L, False), (*R, False)])
        # the one on the right asks: the first part is its own, and it still turns to its partner
        self.assertEqual([duet.role(0, 2, "right"), duet.role(1, 2, "left")], [("left", "right", True), ("right", "left", True)])


if __name__ == "__main__":
    unittest.main()
