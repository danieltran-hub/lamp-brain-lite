"""What a lamp does as a whole, alone or by an invitation with other lamps (invitations.py): shows with a song, demo/dance.py and demo/duet.py, and sets of
basic actions (actions.py). A track that is not ours to publish is put on the lamp by hand. The speaker takes one program at a time, so the voice service
pauses during a show: the show runs as a unit of its own, and however it ends, the voice comes back."""

import asyncio
import hashlib
import json
import os
import re
import socket
import time
from pathlib import Path

import actions as acts
from invitations import Invitations, crystal
from lamps import target
from monitors import acted

DEMO = Path(os.environ.get("DANCES", "/opt/lite/demo"))
PLACE = Path(os.environ.get("DUET_CONFIG", "/var/lib/lite-brain/duet.json"))  # where this lamp stands, as you look at them: {"side": "left"}; only for which way it turns
UNIT = "lite-dance"
FETCH_S = 6  # words are made ready this long before their time


class Dances:
    def __init__(self, robot):
        self.robot, self.now, self.solo = robot, None, False
        self.acting: asyncio.Task | None = None
        self.acted, self.said = -1e9, set()  # when it was over, and all words that were in it
        self.invitations = Invitations(robot, self)

    def api(self) -> dict:
        return {"dance_529": self.dance_529, "invite": self.invite, "call_off": self.invitations.call_off}

    def dance_529(self) -> asyncio.Task:
        """The 529 shake (529摇), the viral TikTok dance, to its own song; 16 seconds. Alone; with others: invite("dance_529")."""
        return self._once(self._alone("dance_529"))

    def invite(self, actions, to: str = "", at=None) -> asyncio.Task:
        """Other lamps, to do this with it at a certain time, by the clock; at None: as soon as they can. Await it for num_participants, once they have said
        yes or no; 0: nobody joins, and it is not done. What was agreed is then done by itself."""
        actions, start = acts.check(actions), acts.moment(at)
        acted()
        return asyncio.ensure_future(self._invite(actions, target(to), start))

    async def _invite(self, actions: list, to: str, start: float | None) -> int:
        await self._spoken()
        inv, why = await self.invitations.send(actions, to, start)
        if not inv:
            self.robot.emit("high", "result", f"nobody joins, so it is not done: {why}. Tell them")
            return 0
        return max(inv.row.values()) + 1

    def _once(self, show) -> asyncio.Task:
        if self.now and not self.now.done():
            show.close()  # asked twice, danced once
        else:
            self.now = asyncio.ensure_future(show)

        async def end(now):
            return await asyncio.shield(now)  # a reply that is cut does not end the show, nor may the lamp lose sight of it
        return asyncio.ensure_future(end(self.now))

    async def _spoken(self) -> None:
        await asyncio.sleep(1)  # words of the same reply come first
        while self.robot.speaking:
            await asyncio.wait(set(self.robot.speaking.values()))

    # ---- a show ------------------------------------------------------------------------------
    async def _alone(self, show: str) -> str:
        if not (DEMO / acts.SHOWS[show]).exists():
            self.robot.emit("low", "result", "the song of this dance is not on this lamp: danced a shimmy, without music")
            return await self.robot.gesture("shimmy")
        await self._spoken()
        if self.invitations.busy():
            return "you are doing something with another lamp"
        self.solo = True
        try:
            failed = await self._unit("dance.py")
        finally:
            self.solo = False
        if failed:
            self.robot.emit("low", "result", "error: the dance broke off")
        return "failed" if failed else "danced"

    async def _battle(self, to: str) -> str:
        """For demo/run: the whole of it, and how it went."""
        await self._spoken()
        inv, what = await self.invitations.send([{"dance_duet": True}], to)
        danced, what = await asyncio.shield(inv.task) if inv else (False, what)
        self.robot.bus.publish("dance/over", {"danced": danced, "what": what}, kind="event")
        if not danced:
            self.robot.emit("high", "result", f"no dance: {what}. Tell them")
        return f"danced with {what}" if danced else "no dance"

    async def run(self) -> None:
        async def listen(topic):
            async for m in self.robot.bus.subscribe(topic):
                try:
                    async with asyncio.timeout(10):
                        await self.heard(m)
                except Exception as e:  # noqa: BLE001  one bad message is not the end of listening
                    print(f"{topic}: {type(e).__name__}: {e}", flush=True)
        await asyncio.gather(*(listen(t) for t in ("lamps/signal", "dance/ask", "dance/stop")))

    async def heard(self, m) -> None:
        """A message of another lamp's code, or dance/ask and dance/stop of this one's own bus (demo/run)."""
        d = m.data or {}
        if m.topic == "dance/ask":
            self._once(self._battle(target(d.get("to"))))
        elif m.topic == "dance/stop":
            if self.invitations.busy():
                await self.halt()
        elif d.get("mine"):
            await self.invitations.heard(d)

    # ---- what invitations.py asks of it ------------------------------------------------------------
    def me(self) -> str:
        return socket.gethostname().split(".")[0]

    def side(self) -> str:
        """Where it stands, which no index can tell: it turns to its partner. Empty: not said, then as its index goes."""
        try:
            side = json.loads(PLACE.read_text()).get("side")
        except (OSError, ValueError, AttributeError):
            return ""
        return side if side in ("left", "right") else ""

    def version(self, actions: list) -> str:
        """The same on every lamp with the same steps; empty without them or the song."""
        if not (show := acts.show(actions)):
            return acts.VERSION
        try:
            return hashlib.md5(b"".join((DEMO / f).read_bytes() for f in ("dance.py", "duet.py"))).hexdigest()[:8] if (DEMO / acts.SHOWS[show]).exists() else ""
        except OSError:
            return ""

    def alone(self) -> bool:
        return self.solo

    async def perform(self, actions: list, code: str = "", start: float | None = None, leads: bool = True) -> int:
        """code: of the invitation it is done for; without one it is done alone, as index 0 of 1. start: by the crystal."""
        index, num_participants = self.invitations.place(code) if code else (0, 1)
        start = crystal(time.time() + acts.ready(actions)) if start is None else start
        show, role = acts.show(actions), "lead" if leads else "follow"
        if show == "dance_duet":
            return await self._unit("duet.py", repr(start), "battle", str(index), str(num_participants), role, self.side() or "-")
        if show:
            return await self._unit("dance.py", repr(start), role)
        self.said = acts.words(actions)
        self.acting = asyncio.ensure_future(self._act(actions, start))
        await asyncio.wait({self.acting})
        return 1 if self.acting.cancelled() or self.acting.exception() else 0

    def is_a_lamp(self, heard: str) -> bool:
        """Whether that was another lamp in what they do at the same time: most of it are words of it, then or just after. "Stop" is always a person."""
        words = re.findall(r"[^\W_]+(?:'\w+)?", heard.replace("(to you)", "").lower())
        going = self.acting and not self.acting.done()
        return bool(words and (going or time.monotonic() - self.acted < 3) and "stop" not in words and sum(w in self.said for w in words) / len(words) >= 0.6)

    async def _act(self, actions: list, start: float) -> None:
        async def at(seconds: float):
            await asyncio.sleep(max(0, start + seconds - crystal(time.time())))

        async def say(text: str, when: float):  # how long the speech service takes is never the same: fetched ahead, and held until its time
            await at(when - FETCH_S)
            if (said := await robot.say(text, at=start + when)) != "spoken":
                robot.emit("low", "result", f"error: your part {text!r} was not spoken: {said}")
        robot, going = self.robot, set()
        still = (robot.sense("life/state", 10) or {}).get("still")  # then without the moves
        actions = sorted(actions, key=lambda a: a.get("after", 0))
        try:
            if acts.moves(actions) and not still:
                going.add(robot.move({"nod": 3, "hold": 0.5}))  # up, before it begins
            for a in actions:
                if "say" in a:
                    going.add(line := asyncio.ensure_future(say(a["say"], a.get("after", 0))))
                    line.add_done_callback(lambda t: t.cancelled() and self.acting and self.acting.cancel())  # a person spoke: all of it ends
            for a in actions:
                await at(a.get("after", 0))
                print(f"invitation: {1000 * (crystal(time.time()) - start - a.get('after', 0)):.0f} ms late: {json.dumps(a, ensure_ascii=False)}", flush=True)
                if a.get("light") == "rainbow":
                    robot.light_effect("rainbow")
                elif "light" in a:
                    robot.light(a["light"])
                if not still:
                    going |= {getattr(robot, what)(a[what]) for what in ("gesture", "dance", "move") if what in a}
            if going:
                await asyncio.wait(going, timeout=30)
        finally:
            self.acted = time.monotonic()
            for t in going:
                t.cancel()

    async def halt(self) -> None:
        if self.acting and not self.acting.done():
            self.acting.cancel()
            return
        await (await asyncio.create_subprocess_exec("systemctl", "stop", "--no-block", UNIT)).wait()

    # ---- the show itself ------------------------------------------------------------------------
    async def _unit(self, program: str, *rest: str) -> int:
        show = await asyncio.create_subprocess_exec(
            "systemd-run", "--quiet", "--collect", "--wait", f"--unit={UNIT}", "--property=RuntimeMaxSec=150",
            "--property=ExecStopPost=/usr/bin/systemctl start lite-voice", f"--setenv=PAI_BUS_ROOT={self.robot.bus.root}",
            "--setenv=PYTHONUNBUFFERED=1", f"--setenv=DUET_SIZE={os.environ.get('DUET_SIZE', '1')}",
            "/opt/lite/.venv/bin/python", str(DEMO / program), *rest)
        failed = await show.wait()
        for _ in range(40):  # what is said next needs a voice
            if self.robot.bus.has_listener("voice/say_stream"):
                break
            await asyncio.sleep(0.25)
        return failed
