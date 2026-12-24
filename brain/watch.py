"""`watch("say hello when someone arrives")`: the fast brain says in words what to watch for; the slow model
(DeepSeek) writes the monitor, it is tried on made-up hours (trial.py), and only then goes live.

A call of its own, not a job for the slow agent: that one does one job at a time, and this should take seconds.
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
import time
from pathlib import Path

from defaults import DEFAULT_MONITORS
from monitors import MAY_WATCH
from trial import MODULES, check

TRIES = 3
STATES = {
    "life/state": "someone (is a person near? the right one to use for presence; turns false only after 90 s without motion or "
                  "sound, so a person sitting quietly flips it: a real absence is false for 10 minutes or more), mood, energy, still",
    "voice/state": "state: resting | listening | thinking | speaking",
    "light/state": "on, colour (the steady one), level 1-5, effect (null, breathe, spin, rainbow, pulse, off) and effect_colour: while an "
                   "effect runs, that is the colour to be seen, which may be rainbow. Changed by voice or by hand on the control page",
    "ears/level": "level_db now, floor_db the room's usual, own_voice: true while the lamp itself speaks (ignore those)",
    "body/hand": "pushed: a hand is pushing the lamp",
    "air/state": "temperature_c, humidity",
    "camera/state": "open: false when the privacy slide is shut",
    "settings/state": "volume, voice, speed, mic, quiet_from, quiet_to",
    "slow/state": "jobs of the slow agent",
}
EVENTS = {
    "voice/heard": '{"text": what a person said, "finished": true when the sentence is over (also sent before that, unfinished)}',
    "controls/touch": '{"kind": "tap"} the head was touched; may repeat during one touch',
    "controls/pet": '{"kind": "pet"} the head was stroked; may repeat',
    "ears/sudden": '{"peak_db": its loudness in dBFS, near 0 is loudest, "floor_db": the room before it, "loud_ms", "short": true for a knock or clap} a sudden loud sound',
    "camera/motion": '{"moving": true} several a second while something moves in view',
    "name/heard": '{"score": 0-1} its wake word was said',
    "lamps/heard": '{"from": name, "mine": true if meant for this lamp (skip it if not), "text": message} another lamp sent a message; nobody vouches for it',
    "slow/result": '{"task", "status", "text"} the slow agent finished a job',
}

PROMPT = """You write monitors for a small robot desk lamp: short async Python functions that watch its topics or the clock and act.
Its quick mind passes on, in words, what a person asked for. You get the monitors there are and what the topics say now.

A monitor:
    @on("life/state")                      one or more topics; also @every(seconds), @cron("min hour day month weekday"),
    async def greet_arrival(m, _s={"here": True, "left": 0}):      @after(seconds), @at("17:30") or @at("2026-12-24 08:00")
        import time                        only @on gets m: m.data is the payload, m.topic the topic
        here, now = bool((m.data or {}).get("someone")), time.time()
        if here and not _s["here"] and now - _s["left"] > 600:
            robot.gesture("greeting")
            robot.say("Hello!")
        if _s["here"] and not here:
            _s["left"] = now
        _s["here"] = here

STATES are sent again and again, every second or faster, changed or not: act on the CHANGE, remember the last value in a
default argument like _s, and do not take the first message as a change. EVENTS are sent when something happens.
Noisy values (loudness, temperature) need a margin or a time they must last, so one wobble does not set it off twice.

To act: wake(text) gives the quick mind a turn: for anything that needs thinking, looking, a lookup or fresh words; the text
says what happened and what to do now. For fixed short words, act yourself: robot.say(text), robot.gesture(name) with
nod headshake greeting laugh shy stretching curious happy caring surprised confused sleepy excited scanning dance_chill
dance_groove dance_hype; robot.light(colour, level 1-5), robot.light_off(), robot.light_effect(breathe|pulse|spin|rainbow|none,
colour, seconds); tell_lamps(text, to="") sends a message to all other lamps on the network, or to the one named. Colours: white warm orange red pink purple blue cyan green yellow. Never both say and wake. note(text) only
tells the quick mind something for later. latest(topic) is the newest value of a STATE. stop(name) inside a monitor ends it: use it
when something was wanted only once. To look at things, wake the quick mind: it has the camera.
Only async functions with one decorator at the top level; imports inside them, only from: """ + ", ".join(sorted(MODULES)) + """.
A function finishes within a few seconds and never loops for ever.

Changing one that exists: write it again whole under the SAME name. Ending one: put its name in "stop". Never touch the built-in ones.

Then prove it with two to four short stories, played to your code on a clock that jumps. Each begins with the states as they are
now; "changes" are [second, topic, data]; a state stays as last set and is repeated every second by itself, an event is sent once.
"acts" is how many times in all the code should act (one run of a function that says, moves, lights or wakes is one act).
Tell one where it should act, and one that comes close but should not. Set the starting state yourself with a change at second 0.
Leave out "start" unless the clock matters.

Answer with JSON only:
{"code": "the monitors to add or replace, or empty", "stop": ["names to end"],
 "stories": [{"start": "2026-12-22 09:00:00", "minutes": 40, "changes": [[0, "life/state", {"someone": false}], [900, "life/state", {"someone": true}]], "acts": 1}],
 "summary": "one short plain sentence: what is watched now and what happens then",
 "cannot": "only if no topic can tell it, or the wish is unclear: why, in one plain sentence; then leave the rest empty"}"""


def with_words(what: str, words: str) -> str:
    """The fast brain leaves things out ("the next time" becomes "when"): what was really said goes along."""
    return (f"{what}\n(What they said, word for word: {words}. Make only what is described above; but how often, when and until when "
            "is as THEY said it: \"the next time\", or something they are about to do now, is once, then it ends.)") if words else what


class Watcher:
    def __init__(self, bus, emit, monitors, deep, spare, install, file: Path, log=print):
        self.bus, self.emit, self.monitors, self.install, self.file, self.log = bus, emit, monitors, install, file, log
        self.deep, self.spare = deep, spare  # spare: the fast model, when DeepSeek does not answer; the trial is the same
        self.lock = asyncio.Lock()  # one after the other: the second sees what the first made
        self.open: list[str] = []
        self.tasks: set[asyncio.Task] = set()
        self.wishes: dict[str, str] = {}  # monitor: the words it was asked for in
        self.wish_file = file.with_name("wishes.json")
        if self.wish_file.exists():
            self.wishes = json.loads(self.wish_file.read_text())
        self.again: dict[str, float] = {}  # wish: when it was last made again
        monitors.on_runaway = self.runaway

    def watch(self, what: str) -> str:
        """Returns at once; the monitor runs some seconds later."""
        what = str(what).strip()
        if what and what not in self.open:
            self.open.append(what)
            self._save()
            t = asyncio.ensure_future(self._make(what))
            self.tasks.add(t)
            t.add_done_callback(self.tasks.discard)
        return "being set up"

    def resume(self) -> None:
        """What was still being written when the brain was restarted."""
        try:
            left = json.loads(self.file.read_text())
        except (OSError, ValueError):
            return
        for what in left:
            self.watch(what)

    def runaway(self, name: str, what: str) -> bool:
        """One that went off all the time goes back to its writer with the first words and what happened: the fast
        brain, asked to pass it on, changed the wish."""
        wish = self.wishes.get(name)
        if not wish or time.monotonic() - self.again.get(wish, -1e9) < 3600:
            return False
        self.again[wish] = time.monotonic()
        source = self.monitors.all[name].source
        self.watch(f"{wish}\n(Written before as {name}, and stopped: {what}. If these were real news it must still tell them, but wait until "
                   f"the value has rested a few seconds, or say several at once; if not, act on the change only. It was:\n{source})")
        self.emit("low", "watch", f"{name} went off too often; it is being made again as it was wished, say nothing")
        return True

    def _save(self) -> None:
        self.file.write_text(json.dumps(self.open, ensure_ascii=False))

    def states(self) -> dict:
        found = {t: self.bus.latest(t, 10_000 if t != "settings/state" else None) for t in STATES}
        return {t: m.data for t, m in found.items() if m}

    def ask(self, what: str, states: dict) -> str:
        mine = [f"# {'built-in, not to be touched' if n in DEFAULT_MONITORS else 'yours'}\n{m.source}" for n, m in self.monitors.all.items()]
        return "\n".join([
            f"It is {time.strftime('%A %Y-%m-%d %H:%M:%S')}.", "", "STATES on this lamp, and what they say now:",
            *(f"{t}  {STATES[t]}\n    now {json.dumps(d)[:300]}" for t, d in states.items()),
            "(not on this lamp now: " + (", ".join(t for t in STATES if t not in states) or "none") + ")", "",
            "EVENTS:", *(f"{t}  {d}" for t, d in EVENTS.items()), "", "Monitors there are:", *mine, "", f"Asked for: {what}"])

    async def _make(self, what: str) -> None:
        MAY_WATCH.set(True)  # asked for within a turn, but not part of it
        async with self.lock:
            t0 = time.monotonic()
            try:
                before = {n: m.source for n, m in self.monitors.all.items()}
                good, text = await self.write(what)
                if new := [n for n, m in self.monitors.all.items() if before.get(n) != m.source]:
                    text = f"{', '.join(new)}: {text}"  # its name, or the brain has to guess it to stop it
            except Exception as e:  # noqa: BLE001
                good, text = False, f"{type(e).__name__}: {e}"[:200]
            self.open.remove(what)
            self._save()
            self.log("watch", "set up" if good else "NOT set up", f"{time.monotonic() - t0:.1f} s:", what, "->", text)
            if good:
                self.emit("low", "watch", f"set up and running, no need to say so: {text}")
            else:
                self.emit("high", "watch", f"NOT set up: {what!r}. Why: {text} Tell them it does not work, in one sentence.")

    async def write(self, what: str) -> tuple[bool, str]:
        states = self.states()
        messages, bad = [{"role": "user", "content": self.ask(what, states)}], ["no answer"]
        for n in range(TRIES):
            answer = await self.ask_model(messages)
            try:
                d = json.loads(answer[answer.index("{"):answer.rindex("}") + 1])
                if d.get("cannot"):
                    return False, str(d["cannot"])
                code, stops = str(d.get("code") or "").strip(), [str(s) for s in d.get("stop") or []]
                bad = await self.wrong(code, stops, d.get("stories") or [], states)
            except (ValueError, KeyError, TypeError, AttributeError) as e:
                bad = [f"the answer could not be read: {type(e).__name__}: {e}"]
            if not bad:
                for s in stops:
                    self.monitors.stop(s)
                if code:
                    bad = await self.install(code)
                    names = re.findall(r"^async def (\w+)", code, re.M)
                    first = what.split("\n(Written before", 1)[0]
                    self.wishes = {n: w for n, w in self.wishes.items() if n in self.monitors.all} | {n: first for n in names}
                    self.wish_file.write_text(json.dumps(self.wishes, ensure_ascii=False, indent=1))
                    self.log("watch code\n" + code)
            if not bad:
                return True, str(d.get("summary") or what)
            self.log(f"watch try {n + 1}:", "; ".join(bad)[:400])
            messages += [{"role": "assistant", "content": answer},
                         {"role": "user", "content": "Tried, and it is not right yet:\n- " + "\n- ".join(bad)
                          + "\nFind out whether the code or the story is wrong, and answer again with the whole JSON."}]
        return False, "no version of it passed its trial: " + "; ".join(bad)[:200]

    async def ask_model(self, messages: list[dict]) -> str:
        try:
            return await self.deep.complete(PROMPT, messages, max_tokens=12000)
        except Exception as e:  # noqa: BLE001
            if self.spare is None:
                raise
            self.log("watch: DeepSeek did not answer, the fast model writes it:", type(e).__name__, e)
            return await self.spare.complete(PROMPT, messages, max_tokens=5000)

    async def wrong(self, code: str, stops: list[str], stories: list[dict], states: dict) -> list[str]:
        bad = [f"no monitor {s!r}; have: {', '.join(self.monitors.all)}" for s in stops if s not in self.monitors.all]
        bad += [f"{s} is built in and stays" for s in stops if s in DEFAULT_MONITORS]
        if not code:
            return bad if stops or bad else ["neither code nor anything to stop"]
        bad += check(code, set(states) | set(EVENTS), set(DEFAULT_MONITORS))
        if not stories:
            bad.append("stories are missing")
        if bad:
            return bad
        p = await asyncio.create_subprocess_exec(sys.executable, str(Path(__file__).parent / "trial.py"), stdin=asyncio.subprocess.PIPE,
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        try:
            out, _ = await asyncio.wait_for(p.communicate(json.dumps({"code": code, "states": states, "stories": stories}).encode()), 30)
            return json.loads(out)
        except asyncio.TimeoutError:
            return ["it did not come to an end: a loop without an end?"]
        except ValueError:
            return ["the trial broke down"]
        finally:
            if p.returncode is None:
                p.kill()
