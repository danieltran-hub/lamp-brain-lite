"""The `robot` object the brain's code drives. Every action is a bus message or a
socket datagram to one of the basic components; nothing here decides anything.

Speech goes out as a stream (`voice/say_stream`, spoken by voice-io as the text
arrives), or, on the old lampOS build, sentence by sentence through say.sock.
"""

from __future__ import annotations

import asyncio
import os
import re
import secrets
import time

import motion
import settings
from bus import Bus, call_unix_line, send_unix_dgram
from monitors import CURRENT
from steps import Speech

GESTURES = ["nod", "headshake", "greeting", "laugh", "shy", "stretching", "idle", "acknowledge",
            "curious", "happy", "caring", "surprised", "confused", "sleepy", "excited", "scanning",
            "listening", "dance_chill", "dance_groove", "dance_hype", "dance_waltz", "dance_jazz"]
COLOURS = ["white", "warm", "orange", "red", "pink", "purple", "blue", "cyan", "green", "yellow"]
_NOBODY = CURRENT.get()  # what CURRENT says outside a monitor


def in_monitor() -> bool:
    return CURRENT.get() != _NOBODY


_SENTENCE_END = re.compile(r"[.!?…]+[\"')\]]*\s")


class Done:
    """What instant actions return, so `await robot.light(...)` is fine too."""

    def __await__(self):
        return iter(())


class Robot:
    def __init__(self, bus: Bus, emit, run_dir: str = "/run/pai-body"):
        self.bus = bus
        self.emit = emit  # emit(priority, source, text): results the brain should hear
        self.mood_sock = os.environ.get("BODY_MOOD_SOCK", f"{run_dir}/mood.sock")
        self.say_mode = os.environ.get("SAY_MODE", "stream")  # stream | sock
        self.say_sock = os.environ.get("SAY_SOCK", "/run/pai-say/say.sock")
        self.speaking: dict[str, asyncio.Task] = {}
        self.unprompted = False  # this turn is the lamp's own idea: it may move, rarely speak
        self.spoke_unprompted = -1e9
        self.asked_at = -1e9  # when a person last spoke to it or touched it
        self.frames: list[dict] = []  # what see() brought, for the next turn
        self.said_by: dict[str, float] = {}  # monitors that spoke for themselves
        self.said: list[str] = []  # what was said since the brain last looked

    # ---- speech ---------------------------------------------------------------
    def say(self, text) -> asyncio.Task:
        """Speak; starts at once. Accepts a str or a Speech (an f-string the runner made
        streamable). Await the result for "spoken" or "interrupted"."""
        speech = text if isinstance(text, Speech) else Speech([str(text)])
        if in_monitor():
            self.said_by[CURRENT.get()] = time.monotonic()
        elif self.unprompted:  # a reminder's own words are always said
            if not self.may_speak():
                return asyncio.ensure_future(self._unsaid())
            self.spoke_unprompted = time.monotonic()
        if self.say_mode == "sock":
            coro = self._say_by_sentence(speech)
        else:
            coro = self._say_stream(speech)
        task = asyncio.ensure_future(coro)
        key = secrets.token_hex(4)
        self.speaking[key] = task
        task.add_done_callback(lambda _: self.speaking.pop(key, None))
        return task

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

    async def _say_stream(self, speech: Speech) -> str:
        sid = secrets.token_hex(6)
        done = self.bus.subscribe("voice/say_done")
        try:
            async for chunk in speech.chunks():
                self.bus.publish("voice/say_stream", {"id": sid, "text": chunk, "end": False}, kind="event")
            self.bus.publish("voice/say_stream", {"id": sid, "text": "", "end": True}, kind="event")
            while True:
                m = await done.recv(timeout=60)
                if (m.data or {}).get("id") == sid:
                    result = m.data.get("result", "spoken")
                    break
        except asyncio.CancelledError:
            self.bus.publish("voice/say_stream", {"id": sid, "text": "", "end": True, "cancel": True}, kind="event")
            result = "interrupted"
            raise
        except asyncio.TimeoutError:
            result = "unknown (no answer from voice-io)"
        finally:
            done.close()
            self.said.append(f"{speech.text_so_far!r} ({locals().get('result', 'interrupted')})")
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
        for t in list(self.speaking.values()):
            t.cancel()

    # ---- body -------------------------------------------------------------------
    def gesture(self, name: str) -> asyncio.Task:
        """Play a named clip: nod, headshake, greeting, laugh, shy, stretching, acknowledge,
        curious, happy, caring, surprised, confused, sleepy, excited, scanning, listening,
        dance_chill, dance_groove, dance_hype, dance_waltz, dance_jazz."""
        if name not in GESTURES:
            raise ValueError(f"no gesture {name!r}; have: {', '.join(GESTURES)}")
        sub = self.bus.subscribe("body/gesture")  # before asking, so the end is not missed
        send_unix_dgram(self.mood_sock, {"gesture": name, "source": "brain", "priority": "conversation"})
        return asyncio.ensure_future(self._gesture_end(sub))

    async def _gesture_end(self, sub) -> str:
        try:
            end = time.monotonic() + 30
            while (left := end - time.monotonic()) > 0:
                m = await sub.recv(timeout=left)
                state = (m.data or {}).get("state", "")
                if state in ("over", "ended", "done", "dropped", "interrupted"):
                    return state
            return "timeout"
        except asyncio.TimeoutError:
            return "timeout"
        finally:
            sub.close()

    def dance(self, style: str = "groove") -> asyncio.Task:
        """chill, groove, hype, waltz or jazz."""
        return self.gesture(f"dance_{style}")

    def move(self, *poses, hold: float = 0.3) -> asyncio.Task:
        """Your own motion: poses in degrees from standing, gone through in order, then back.
        move({"turn": 60, "nod": -20}, {"turn": -60}); a pose may end with {"hold": seconds}."""
        sub = self.bus.subscribe("body/gesture")  # before asking, so the end is not missed
        self.moves = getattr(self, "moves", 0) + 1
        move = {"name": f"brain-{self.moves % 1000}", "step_ms": motion.STEP_MS, "frames": motion.frames(poses, hold)}
        send_unix_dgram(self.mood_sock, {"move": move, "source": "brain", "priority": "conversation"})
        return asyncio.ensure_future(self._gesture_end(sub))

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
    def light(self, colour: str | None = None, level: int | None = None, on: bool = True) -> Done:
        """Set the lamp's light. colour: white, warm, orange, red, pink, purple, blue, cyan,
        green, yellow. level 1 (dim) to 5 (bright)."""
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

    def light_effect(self, effect: str, colour: str | None = None, seconds: float | None = None) -> Done:
        """breathe, pulse, spin, rainbow, off, or none (back to the steady light)."""
        self.bus.publish("light/effect", {"effect": effect, "colour": colour, "seconds": seconds}, kind="event")
        return Done()

    def light_pixels(self, pixels: list[list[int]]) -> Done:
        """Set the 32 ring pixels yourself: [[r, g, b], ...] 0-255 (repeated if fewer)."""
        self.bus.publish("light/pixels", {"pixels": pixels}, kind="event")
        return Done()

    # ---- senses and raw bus ---------------------------------------------------------
    def sense(self, topic: str, max_age_s: float | None = None):
        """The newest value of a `latest` topic, e.g. room/presence, air/state, ears/level."""
        m = self.bus.latest(topic, None if max_age_s is None else int(max_age_s * 1000))
        return m.data if m else None

    def publish(self, topic: str, payload, kind: str | None = None) -> Done:
        self.bus.publish(topic, payload, kind=kind)
        return Done()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    def stop(self) -> Done:
        """Stop speaking (motion clips finish on their own)."""
        self.hush()
        return Done()

