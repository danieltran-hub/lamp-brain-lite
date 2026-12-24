"""The `robot` object the brain's code drives. Every action is a bus message or a
socket datagram to one of the basic components; nothing here decides anything.

Speech goes out as a stream (`voice/say_stream`, spoken by voice-io as the text
arrives), or, on the old lampOS build, sentence by sentence through say.sock.
"""

from __future__ import annotations

import asyncio
import os
import random
import re
import secrets
import time

import motion
import settings
from bus import Bus, call_unix_line, send_unix_dgram
from monitors import CURRENT, acted
from steps import Speech

GESTURES = ["nod", "headshake", "greeting", "laugh", "shy", "stretching", "idle", "acknowledge",
            "curious", "happy", "caring", "surprised", "confused", "sleepy", "excited", "scanning",
            "listening", "dance_chill", "dance_groove", "dance_hype", "dance_waltz", "dance_jazz"]
NEAR = {"thinking": "curious", "think": "curious", "wonder": "curious", "dreamy": "sleepy", "calm": "sleepy", "yawn": "sleepy",
        "wave": "greeting", "hello": "greeting", "bow": "greeting", "yes": "nod", "no": "headshake", "shake": "headshake",
        "sad": "caring", "love": "caring", "proud": "happy", "smile": "happy", "joy": "happy", "sorry": "shy", "giggle": "laugh",
        "stretch": "stretching", "look_around": "scanning", "scan": "scanning", "dance": "dance_groove", "listen": "listening",
        "surprise": "surprised", "shrug": "confused", "excitement": "excited"}  # what the model also calls them
EFFECTS = ["breathe", "pulse", "spin", "rainbow", "off", "none"]
COLOURS = ["white", "warm", "orange", "red", "pink", "purple", "blue", "cyan", "green", "yellow"]
_NOBODY = CURRENT.get()  # what CURRENT says outside a monitor


def in_monitor() -> bool:
    return CURRENT.get() != _NOBODY


_SENTENCE_END = re.compile(r"[.!?…]+[\"')\]]*\s")


class Done:
    """What instant actions return, so `await robot.light(...)` is fine too."""

    def __await__(self):
        return iter(())


class Ends:
    """How things ended, from one lasting subscription a topic: a publisher looks for new listeners
    only every 0.2 s, so one made for each action could miss a quick answer."""

    def __init__(self, bus: Bus):
        self.bus, self.waiting, self.tasks = bus, {}, {}

    def listen(self, topic: str) -> None:
        if topic not in self.tasks:
            self.waiting[topic] = []
            self.tasks[topic] = asyncio.ensure_future(self._read(topic, self.bus.subscribe(topic)))

    async def _read(self, topic: str, sub) -> None:
        async for m in sub:
            for is_it, fut in self.waiting[topic][:]:
                if not fut.done() and is_it(m.data or {}):
                    fut.set_result(m.data or {})

    async def wait(self, topic: str, is_it, timeout: float) -> dict | None:
        self.listen(topic)
        entry = (is_it, asyncio.get_running_loop().create_future())
        self.waiting[topic].append(entry)
        try:
            return await asyncio.wait_for(entry[1], timeout)
        except asyncio.TimeoutError:
            return None
        finally:
            self.waiting[topic].remove(entry)


class Robot:
    def __init__(self, bus: Bus, emit, run_dir: str = "/run/pai-body"):
        self.bus = bus
        self.emit = emit  # emit(priority, source, text): results the brain should hear
        self.mood_sock = os.environ.get("BODY_MOOD_SOCK", f"{run_dir}/mood.sock")
        self.say_mode = os.environ.get("SAY_MODE", "stream")  # stream | sock
        self.say_sock = os.environ.get("SAY_SOCK", "/run/pai-say/say.sock")
        self.speaking: dict[str, asyncio.Task] = {}
        self.ends = Ends(bus)
        self.body: asyncio.Task | None = None  # what the body does, or will do next
        self.newest = 0
        self.begins: asyncio.Event | None = None  # set once the newest move of its own is under way
        self.dropped = 0  # what was asked for up to here is no longer wanted
        self.swaying: asyncio.Task | None = None
        self.unprompted = False  # this turn is the lamp's own idea: it may move, rarely speak
        self.spoke_unprompted = -1e9
        self.asked_at = -1e9  # when a person last spoke to it or touched it
        self.frames: list[dict] = []  # what see() brought, for the next turn
        self.said_by: dict[str, float] = {}  # monitors that spoke for themselves
        self.said: list[str] = []  # what was said since the brain last looked

    # ---- speech ---------------------------------------------------------------
    def say(self, text, at: float | None = None) -> asyncio.Task:
        """Speak; starts at once. Accepts a str or a Speech (an f-string the runner made
        streamable). Await the result for "spoken" or "interrupted".
        at: made ready now, spoken at that time of the crystal (invitations.py), and nobody is listened for after it."""
        speech = text if isinstance(text, Speech) else Speech([str(text)])
        acted()
        if in_monitor():
            self.said_by[CURRENT.get()] = time.monotonic()
        elif self.unprompted:  # a reminder's own words are always said
            if not self.may_speak():
                return asyncio.ensure_future(self._unsaid())
            self.spoke_unprompted = time.monotonic()
        if self.say_mode == "sock":
            coro = self._say_by_sentence(speech)
        else:
            coro = self._say_stream(speech, at)
        if at is None and self.begins and not self.begins.is_set() and not in_monitor():
            coro = self._with_the_body(coro, self.begins)
        task = asyncio.ensure_future(coro)
        key = secrets.token_hex(4)
        self.speaking[key] = task
        task.add_done_callback(lambda _: self.speaking.pop(key, None))
        if not self.swaying or self.swaying.done():
            self.swaying = asyncio.ensure_future(self._sway())
        return task

    async def _with_the_body(self, coro, begins: asyncio.Event) -> str:
        """Words are quicker than the body: what is said after a move that still waits its turn comes when that move begins."""
        try:
            await asyncio.wait_for(begins.wait(), 25)
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            coro.close()
            raise
        return await coro

    async def _sway(self) -> None:
        """The words can outlast the movement: while it speaks and nothing moves, small turns of the head."""
        side, idle = random.choice((-1, 1)), 0.0
        while self.speaking:
            await asyncio.sleep(0.25)
            still = (self.sense("life/state") or {}).get("still")
            idle = 0.0 if still or (self.body and not self.body.done()) else idle + 0.25
            if idle >= 1.25 and self.speaking:
                self._act("sway", {"move": {"name": "sway", "step_ms": motion.STEP_MS, "frames": motion.frames(
                    [{"turn": side * random.uniform(5, 14), "nod": random.uniform(1, 8)}], random.uniform(0.6, 1.2))}},
                    quiet=True)
                side, idle = -side, 0.0

    def may_speak(self) -> bool:
        """Unprompted: at most once an hour, to someone who is there, never in the quiet hours."""
        conf = settings.current(self.bus)
        return (conf["remarks_min"] > 0 and not settings.is_quiet(time.localtime().tm_hour, conf) and self.someone_here()
                and time.monotonic() - self.spoke_unprompted > conf["remarks_min"] * 60)

    def someone_here(self) -> bool:
        """life/state says it even while the lamp keeps still; room/presence is what the body is told."""
        m = self.bus.latest("life/state", 5000) or self.bus.latest("room/presence", 5000)
        return bool(m and (m.data or {}).get("someone"))

    @staticmethod
    async def _unsaid() -> str:
        return "not said (you spoke up on your own not long ago, or nobody is here)"

    # ---- eyes -----------------------------------------------------------------
    def see(self, seconds: float = 3, frames: int = 6) -> asyncio.Task:
        """Look at the last seconds; the pictures come with your next turn."""
        return asyncio.ensure_future(self._see(seconds, frames))

    async def _see(self, seconds: float, frames: int) -> str:
        # The pictures go to our own model. SEE_ALONE=0: only when a person has just asked.
        if time.monotonic() - self.asked_at > 120 and os.environ.get("SEE_ALONE") == "0":
            self.frames = [{"why": "you only look when a person has just asked for something"}]
            return self.frames[0]["why"]
        rid, got = secrets.token_hex(4), []
        sub = self.bus.subscribe("camera/frame")
        try:
            self.bus.publish("camera/see", {"id": rid, "seconds": seconds, "frames": frames}, kind="event")
            while True:
                d = (await sub.recv(timeout=2)).data or {}
                if d.get("id") != rid:
                    continue
                if not d.get("n"):
                    self.frames = [{"why": d.get("why", "no picture")}]
                    return "could not look: " + self.frames[0]["why"]
                got.append(d)
                if len(got) == d["n"]:
                    self.frames = got
                    return f"{len(got)} frames"
        except asyncio.TimeoutError:
            self.frames = got or [{"why": "the camera did not answer"}]
            return "could not look: the camera did not answer"
        finally:
            sub.close()

    async def _say_stream(self, speech: Speech, at: float | None = None) -> str:
        timed = {} if at is None else {"at": at, "follow": False}
        sid, result = secrets.token_hex(6), "interrupted"
        self.ends.listen("voice/say_done")
        try:
            async for chunk in speech.chunks():
                self.bus.publish("voice/say_stream", {"id": sid, "text": chunk, "end": False} | timed, kind="event")
            self.bus.publish("voice/say_stream", {"id": sid, "text": "", "end": True} | timed, kind="event")
            before = 60 if len(self.speaking) > 1 else 0  # others may be spoken first
            d = await self.ends.wait("voice/say_done", lambda d: d.get("id") == sid,
                                     30 + before + len(speech.text_so_far) / 8)
            result = d.get("result", "spoken") if d else "unknown (no answer from voice-io)"
        except asyncio.CancelledError:
            self.bus.publish("voice/say_stream", {"id": sid, "text": "", "end": True, "cancel": True}, kind="event")
            raise
        finally:
            self.said.append(f"{speech.text_so_far!r} ({result})")
        return result

    async def _say_by_sentence(self, speech: Speech) -> str:
        """Old build: say.sock takes whole texts, so send each finished sentence."""
        buf, result = "", "spoken"
        try:
            async for chunk in speech.chunks():
                buf += chunk
                while (m := _SENTENCE_END.search(buf)):
                    sentence, buf = buf[:m.end()].strip(), buf[m.end():]
                    result = await self._say_sock(sentence)
            if buf.strip():
                result = await self._say_sock(buf.strip())
        finally:
            self.said.append(f"{speech.text_so_far!r} ({result})")
        return result

    async def _say_sock(self, text: str) -> str:
        last = "spoken"
        async for reply in call_unix_line(self.say_sock, {"skill": "brain", "text": text, "exact": True},
                                          timeout=30):
            last = reply.get("state") or reply.get("result") or str(reply)
            if last in ("spoken", "dropped", "refused", "expired"):
                break
        return last

    def hush(self) -> None:
        """Stop speaking now."""
        self.newest += 1  # nor do what was still to come
        self.dropped = self.newest
        for t in list(self.speaking.values()):
            t.cancel()

    # ---- body -------------------------------------------------------------------
    def gesture(self, name: str) -> asyncio.Task:
        """Play a named clip: nod, headshake, greeting, laugh, shy, stretching, acknowledge,
        curious, happy, caring, surprised, confused, sleepy, excited, scanning, listening,
        dance_chill, dance_groove, dance_hype, dance_waltz, dance_jazz."""
        name = NEAR.get(name, name)
        if name.removeprefix("dance_") in motion.DANCES:
            return self.move(name.removeprefix("dance_"))
        if name not in GESTURES:  # not worth losing the rest of the reply for
            self.emit("low", "result", f"no gesture {name!r}, nothing moved; have: {', '.join(GESTURES)}")
            return asyncio.ensure_future(asyncio.sleep(0, "no such gesture"))
        return self._act(name, {"gesture": name})

    def _act(self, name: str, what: dict, quiet: bool = False, all_of_it: bool = False) -> asyncio.Task:
        """One body: what comes while it moves waits for its turn. Of the recorded gestures beside talking only
        the newest waits; its own moves, and all in its own time, are each played, or a story would lose its middle."""
        if not quiet:
            acted()
        self.newest += 1
        self.body = asyncio.ensure_future(self._do(name, what, self.body, self.newest, quiet, all_of_it or (self.unprompted and not in_monitor()),
                                                   self.begins if all_of_it else None))
        return self.body

    async def _do(self, name: str, what: dict, before: asyncio.Task | None, number: int, quiet: bool, all_of_it: bool = False,
                  begins: asyncio.Event | None = None) -> str:
        try:
            return await self._done(name, what, before, number, quiet, all_of_it, begins)
        finally:
            if begins:
                begins.set()

    async def _done(self, name, what, before, number, quiet, all_of_it, begins) -> str:
        if before and not before.done():
            await asyncio.wait({before})
            if number <= self.dropped or (number != self.newest and not all_of_it):
                return "skipped"
        if begins:
            begins.set()
        self.ends.listen("body/gesture")
        end = asyncio.ensure_future(self.ends.wait("body/gesture", lambda d: d.get("name", name) == name and d.get("state")
                                                   in ("over", "ended", "done", "dropped", "interrupted"), 20))
        await asyncio.sleep(0)  # waiting before asking
        try:
            send_unix_dgram(self.mood_sock, what | {"source": "brain", "priority": "conversation"})
        except OSError:
            end.cancel()
            if not quiet:
                self.emit("low", "result", f"{name} was not done: the body is not running")
            return "no body"
        d = await end
        if d is None:
            return "timeout"
        if not quiet and d["state"] == "dropped" and "cannot play" in (d.get("why") or ""):  # nothing moved: the brain must know
            self.emit("high", "result", f"error: {name} was not done: {d['why'].split('cannot play: ')[-1][:200]}")
        elif not quiet and "keep up" in (d.get("why") or ""):
            self.emit("low", "result", f"{name} was cut short: {d['why'].removeprefix('dropped: ')}")
        return d["state"]

    def dance(self, style: str = "groove") -> asyncio.Task:
        """chill, groove, hype, waltz or jazz."""
        return self.gesture(f"dance_{style}")

    def move(self, *poses, hold: float = 0.3) -> asyncio.Task:
        """Your own motion: poses in degrees from standing, gone through in order, then back.
        move({"turn": 60, "nod": -20}, {"turn": -60}); a pose may end with {"hold": seconds}."""
        if len(poses) == 1 and isinstance(poses[0], (list, tuple)):
            poses = poses[0]
        parts = motion.parts(poses, hold, self.pace() if self.unprompted and not in_monitor() else 1.0)
        for frames in parts:
            self.moves = getattr(self, "moves", 0) + 1
            name = f"brain-{(self.moves - 1) % 8 + 1}"  # used again and again: the body takes 64 names in all until it restarts
            self.begins = asyncio.Event()
            task = self._act(name, {"move": {"name": name, "step_ms": motion.STEP_MS, "frames": frames}}, all_of_it=True)
        return task

    def pace(self) -> float:
        """In its own time the body is as quick as the lamp has energy; what a person asks for goes at its usual speed."""
        life = self.sense("life/state", 60) or {}
        return motion.pace(float(life["energy"]), float(life.get("sleepy", 0))) if "energy" in life else 1.0

    @staticmethod
    def shows(mood: str) -> str:
        poses, rhythms = motion.of_mood(mood)
        return f"the poses of this feeling are {', '.join(poses)} and no others, its rhythms {', '.join(rhythms)}"

    def look(self, x: float, y: float, seconds: float = 2) -> asyncio.Task:
        """Turn to a point of the camera picture, x, y in -1..1 (right and down are +), stay, come back."""
        x, y = (max(-1.0, min(1.0, float(v))) for v in (x, y))
        return self.move({"turn": x * motion.PICTURE[0], "nod": -y * motion.PICTURE[1], "hold": seconds})

    # ---- its own settings (the same ones as on the control page) -------------------
    def set(self, **change) -> Done:
        """volume 0-100, voice, speed 0.7-1.2; kept across restarts."""
        self.bus.publish("settings/command", settings.clean(change), kind="event")
        return Done()

    def louder(self, by: int = 15) -> Done:
        return self.set(volume=settings.current(self.bus)["volume"] + by)

    def still(self, on: bool = True) -> Done:
        """Stop (or take up again) moving of your own accord; kept across restarts."""
        self.bus.publish("life/command", {"still": bool(on)}, kind="event")
        return Done()

    # ---- light -------------------------------------------------------------------
    def light(self, colour: str | None = None, level: int | None = None, on: bool = True, color: str | None = None) -> Done:
        """Set the lamp's light. colour: white, warm, orange, red, pink, purple, blue, cyan,
        green, yellow. level 1 (dim) to 5 (bright)."""
        colour = colour or color
        if colour == "rainbow":
            return self.light_effect("rainbow")
        cur = self.bus.latest("light/state")
        cur = (cur.data if cur else None) or {"on": True, "colour": "warm", "level": 3}
        if colour is not None and colour not in COLOURS:
            raise ValueError(f"no colour {colour!r}; have: {', '.join(COLOURS)}")
        value = {"on": on, "colour": colour or cur.get("colour", "warm"),
                 "level": max(1, min(5, int(level if level is not None else cur.get("level", 3))))}
        self.bus.publish("light/command", value, kind="latest")
        return Done()

    def light_off(self) -> Done:
        self.light(on=False)
        return Done()

    def light_effect(self, effect: str, colour: str | None = None, seconds: float | None = None, speed: float = 1,
                     color: str | None = None) -> Done:
        """breathe, pulse, spin, rainbow, off, or none (back to the steady light). colour: as light(), or rainbow.
        seconds: how long it lasts, None = until changed. speed: 2 is twice as fast."""
        colour = colour or color
        if effect not in EFFECTS:
            raise ValueError(f"no effect {effect!r}; have: {', '.join(EFFECTS)}")
        if colour is not None and colour not in (*COLOURS, "rainbow"):
            raise ValueError(f"no colour {colour!r}; have: {', '.join(COLOURS)}, rainbow")
        if seconds and seconds < 1:
            raise ValueError(f"seconds={seconds} is how long the effect lasts, too short to see; for how fast, use speed=")
        self.bus.publish("light/effect", {"effect": effect, "colour": colour, "seconds": seconds,
                                          "speed": max(0.1, min(5.0, float(speed)))}, kind="event")
        return Done()

    def light_pixels(self, pixels: list[list[int]]) -> Done:
        """Set the 32 ring pixels yourself: [[r, g, b], ...] 0-255 (repeated if fewer)."""
        if not pixels or not all(len(p) == 3 and all(0 <= v <= 255 for v in p) for p in pixels):
            raise ValueError("pixels is a list of [r, g, b], each 0-255")
        self.bus.publish("light/pixels", {"pixels": pixels}, kind="event")
        return Done()

    # ---- senses and raw bus ---------------------------------------------------------
    def sense(self, topic: str, max_age_s: float | None = None):
        """The newest value of a `latest` topic, e.g. room/presence, air/state, ears/level."""
        m = self.bus.latest(topic, None if max_age_s is None else int(max_age_s * 1000))
        return m.data if m else None

    def publish(self, topic: str, payload, kind: str | None = None) -> Done:
        if not self.bus.has_listener(topic):
            raise ValueError(f"nobody listens to {topic!r}: nothing would happen. Use the robot functions")
        self.bus.publish(topic, payload, kind=kind)
        return Done()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    def stop(self) -> Done:
        """Stop speaking (motion clips finish on their own)."""
        self.hush()
        return Done()

