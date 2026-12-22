"""life: what makes the lamp move and want things by itself. No LLM.

It keeps a mood (energy, curiosity, sleepiness) that drifts with the hour, company and what
happens, and turns it into the signals the other components were missing:
  room/presence     someone moved in view, spoke or touched  -> the body stays up, shifts every 20-60 s
  character/energy  1..5                                      -> how lively and how large the body moves
  life/state        the mood, for anyone who asks
  life/moment       "you have a free moment": the brain gets a turn to do something of its own
and one reflex: a sudden sound makes it perk up.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "brain"))
import settings  # noqa: E402
from bus import Bus  # noqa: E402

MOOD_SOCK = os.environ.get("BODY_MOOD_SOCK", "/run/pai-body/mood.sock")
QUIET = tuple(int(h) for h in os.environ.get("QUIET_HOURS", "22-7").split("-"))
PACE = float(os.environ.get("LIFE_PACE", "1"))  # 0.1 = ten times as often, for tests
BASE_PACE = PACE
HOLD_S = float(os.environ.get("LIFE_HOLD_S", "90"))  # someone sitting still at a desk shows no motion for a while
AWAY_S = 600  # gone this long, coming back is an arrival


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def is_quiet(hour: float) -> bool:
    a, b = QUIET
    return hour >= a or hour < b if a > b else a <= hour < b


class Life:
    """The mood and the moments, on a clock given to it (so it can be tested)."""

    def __init__(self, now: float, rng: random.Random | None = None):
        self.rng = rng or random.Random()
        self.energy, self.curiosity, self.sleepy = 0.5, 0.4, 0.2
        self.seen: float | None = None
        self.was_here = False
        self.stepped = self.busy = now
        self.sound = self.perked = -1e9
        self.due = now + 60 * PACE
        self.reason = "you have been awake a little while"

    def here(self, now: float) -> bool:
        return self.seen is not None and now - self.seen < HOLD_S

    def nobody_s(self, now: float) -> int:
        return 0 if self.here(now) else int(now - self.seen) if self.seen is not None else 100_000

    def saw(self, now: float, how: str) -> None:
        """Someone moved, spoke or touched."""
        gone = self.nobody_s(now)
        self.seen = now
        self.energy = min(1.0, self.energy + {"motion": 0.002, "voice": 0.08, "touch": 0.12}[how])
        if how != "motion":
            self.busy = now
        elif gone > AWAY_S:
            self.energy = min(1.0, self.energy + 0.25)
            self.plan(now, 4, "someone just came into view after a while away")

    def heard_sudden(self, now: float) -> bool:
        """True if it should perk up now."""
        self.curiosity = min(1.0, self.curiosity + 0.3)
        first = now - self.sound > 300
        self.sound = now
        if first:
            self.plan(now, 6, "there was a sudden loud sound")
        if now - self.perked < 60:
            return False
        self.perked = now
        return True

    def plan(self, now: float, seconds: float, reason: str) -> None:
        if now + seconds < self.due:
            self.due, self.reason = now + seconds, reason

    def level(self, now: float, hour: float) -> int:
        if is_quiet(hour) or not self.here(now):
            return 1
        return 1 + round(4 * max(0.0, min(1.0, self.energy - 0.4 * self.sleepy)))

    def step(self, now: float, hour: float, resting: bool) -> str | None:
        """Drift the mood; the reason for a free moment if one is due."""
        dt, self.stepped = min(60.0, now - self.stepped), now
        here = self.here(now)
        pull = dt / 900  # moods move over about a quarter of an hour
        want_sleep = 0.9 if is_quiet(hour) else 0.1 if here else 0.5
        self.sleepy += (want_sleep - self.sleepy) * pull
        self.energy += ((0.55 if here else 0.25) - self.energy) * pull
        self.curiosity += (0.7 - self.curiosity) * pull  # bored: wants something new
        if not resting:
            self.busy = now
        if now < self.due or now - self.busy < 15 * PACE:
            return None
        reason = self.reason
        lo, hi = (30, 90) if here else (120, 300)  # the model is our own: turns are cheap
        self.due = now + self.rng.uniform(lo, hi) * PACE * (1.25 - 0.5 * self.curiosity)
        self.reason = "nothing in particular is going on"
        if is_quiet(hour) or self.nobody_s(now) > 1800:  # asleep: nobody to be alive for
            return None
        self.curiosity = max(0.0, self.curiosity - 0.1)
        return reason

    def words(self) -> str:
        e = "lively" if self.energy > 0.65 else "calm" if self.energy > 0.35 else "low on energy"
        c = "curious" if self.curiosity > 0.6 else "content"
        return ", ".join([e, c] + (["sleepy"] if self.sleepy > 0.5 else []))


class LifeIO:
    def __init__(self):
        self.bus = Bus("life")
        self.life = Life(time.monotonic())
        self.moves: list[float] = []
        self.kept = Path(os.environ.get("LIFE_STATE", "/var/lib/lite-life")) / "still"
        self.still = self.kept.exists()  # a person asked it to keep still

    def on_command(self, d, now):
        self.still = bool(d.get("still"))
        log("keeps still" if self.still else "lively again")
        if self.still:
            self.kept.touch()
        else:
            self.kept.unlink(missing_ok=True)

    def resting(self) -> bool:
        m = self.bus.latest("voice/state", max_age_ms=5000)
        return m is not None and (m.data or {}).get("state") == "resting"

    def gesture(self, name: str) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        try:
            s.sendto(json.dumps({"gesture": name, "source": "life", "priority": "idle"}).encode(), MOOD_SOCK)
        except OSError as e:
            log("gesture not sent:", e)
        finally:
            s.close()

    async def follow(self, topic: str, fn) -> None:
        async for m in self.bus.subscribe(topic):
            fn(m.data or {}, time.monotonic())

    def on_motion(self, d, now):
        # two moving pictures within 3 s: one alone is often a flicker
        if d.get("moving"):
            self.moves = [t for t in self.moves if now - t < 3] + [now]
            if len(self.moves) >= 2:
                self.life.saw(now, "motion")

    def on_heard(self, d, now):
        if d.get("finished"):
            self.life.saw(now, "voice")

    def on_sudden(self, d, now):
        hour = time.localtime().tm_hour
        if not self.still and self.resting() and not is_quiet(hour) and self.life.heard_sudden(now):
            log("perks up at a sound")
            self.gesture("curious")

    def follow_settings(self) -> None:
        global QUIET, PACE
        conf = settings.current(self.bus)
        QUIET = (conf["quiet_from"], conf["quiet_to"])
        PACE = BASE_PACE * settings.LIVELINESS[conf["liveliness"]]

    async def tick(self) -> None:
        said = None
        while True:
            self.follow_settings()
            now, t = time.monotonic(), time.localtime()
            life, hour = self.life, t.tm_hour + t.tm_min / 60
            here = life.here(now)
            company = here and not self.still  # the body shifts about while told of someone
            self.bus.publish("room/presence", {"someone": company, "nobody_s": life.nobody_s(now) if company or not here else 100_000},
                             kind="latest", type_name="pai_msgs/RoomPresence", expires_ms=3000)
            level = 1 if self.still else life.level(now, hour)
            self.bus.publish("character/energy", {"level": level, "chosen": False},
                             kind="latest", type_name="pai_msgs/Energy")
            reason = life.step(now, hour, self.resting())
            state = {"mood": life.words(), "energy": round(life.energy, 2), "curiosity": round(life.curiosity, 2),
                     "sleepy": round(life.sleepy, 2), "level": level, "someone": here, "still": self.still}
            self.bus.publish("life/state", state, kind="latest")
            if (here, level) != said:
                said = (here, level)
                log("someone here" if here else "nobody here", f"level {level}", life.words())
            if reason and not self.still:
                log("a free moment:", reason)
                self.bus.publish("life/moment", {"reason": reason, "mood": life.words(), "someone": here}, kind="event")
            self.bus.alive()
            await asyncio.sleep(1)

    async def run(self) -> None:
        await asyncio.gather(self.tick(), self.follow("camera/motion", self.on_motion), self.follow("life/command", self.on_command),
                             self.follow("voice/heard", self.on_heard), self.follow("ears/sudden", self.on_sudden),
                             self.follow("controls/touch", lambda d, now: self.life.saw(now, "touch")),
                             self.follow("controls/pet", lambda d, now: self.life.saw(now, "touch")))


if __name__ == "__main__":
    asyncio.run(LifeIO().run())
