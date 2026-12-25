"""lamp-brain-lite: one low-latency LLM brain on top of the lamp's basic components.

    events (monitors) --low--> pending lines ------------------\
                      --high-> turn: context + pending + event --> LLM streams Python
                                                                    -> StepRunner runs it as it streams
A high event during a turn steers: the turn is cut where it is (what was written so far
stays in the context, marked), actions in flight stop, and a new turn starts.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import signal
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from bus import Bus  # noqa: E402
from context import Context, Memory  # noqa: E402
from dances import Dances  # noqa: E402
from defaults import DEFAULT_MONITORS, GONE  # noqa: E402
from nightly import Nightly  # noqa: E402
from deep import Deep  # noqa: E402
from running import Running  # noqa: E402
from web import CREDENTIAL, Web  # noqa: E402
from lamps import Lamps  # noqa: E402
from llm import LLM, load_env  # noqa: E402
from monitors import MAY_WATCH, Monitors  # noqa: E402
from prompt import PERSONA_AND_API  # noqa: E402
from robot import Robot  # noqa: E402
from slow import SlowBrain  # noqa: E402
from steps import StepRunner, unused_lookups  # noqa: E402
from watch import Watcher, with_words  # noqa: E402

HERE = Path(__file__).parent


def log(*a) -> None:
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def clock() -> str:
    """The time as it is said: 4:51 PM."""
    return time.strftime("%I:%M %p").lstrip("0")


SILENT = ("you stayed silent, but they typed that to you or called you by name, and are waiting. Answer them now in a sentence; "
          "if you are not sure what they mean, say what you do know about it and ask")


UNHEARD = "It broke before you said a word: they are waiting. Do what is still undone and answer them now; `pass` leaves them with nothing"


UNSET = ("you set nothing, so nothing will happen later. If they asked for something to be done after some time, at a time, or when "
         "something happens: set it now with after(...) or watch(...), and do not speak again. If they did not, `pass`")


class Brain:
    def __init__(self, env: dict):
        self.env = env
        self.state = Path(env.get("BRAIN_STATE", HERE.parent / "state"))
        self.state.mkdir(parents=True, exist_ok=True)
        self.bus = Bus("brain")
        self.llm = LLM.from_env(env)
        # decides what to remember; the fast model only answers, unless there is no way to DeepSeek (the simulated lamp)
        self.deep = Deep() if Path(CREDENTIAL).exists() else self.llm
        self.digesting: asyncio.Task | None = None
        self.digest_after = 0.0
        self.events: asyncio.Queue = asyncio.Queue()
        self.robot = Robot(self.bus, self.emit)
        self.dances = Dances(self.robot)
        self.monitors = Monitors(self.bus, self.emit, str(self.state / "monitors.json"), DEFAULT_MONITORS)
        self.memory = Memory(str(self.state / "memory.json"))
        self.ctx = Context(PERSONA_AND_API, self.memory,
                           compact_at=int(env.get("COMPACT_AT", 6000)),
                           hard_limit=int(env.get("COMPACT_HARD", 14000)),
                           store=str(self.state / "messages.json"))
        self.helpers: dict[str, str] = {}  # def name -> source, for the kernel summary
        self.kept_file = self.state / "kept.json"  # things to tell once someone is there
        self.kept: list[str] = json.loads(self.kept_file.read_text()) if self.kept_file.exists() else []
        self.ns: dict = {"robot": self.robot, "slow": SlowBrain(self.bus, self.emit),
                         "tell_lamps": Lamps(self.bus, self.emit).tell,
                         "tell_when_back": self.tell_when_back, "asyncio": asyncio, "remember": self.memory.remember,
                         "Pass": None, "clock": clock, "__name__": "kernel"}
        self.web = Web()
        self.ns |= {"web": self.web, "weather": self.web.weather} | self.dances.api()
        self.ns.update(self.monitors.api())
        self.watcher = Watcher(self.bus, self.emit, self.monitors, Deep(), self.llm, self.install, self.state / "watch.json", log)
        self.ns["watch"] = lambda what: self.watcher.watch(with_words(
            str(what).strip(), self.words[0] if time.monotonic() - self.words[1] < 20 else ""))
        self.words = ("", -1e9)  # what was heard last, and when
        self.pending: list[str] = []
        if self.ctx.messages:
            self.pending.append(self._line("note", "you were restarted; if you were in the middle of saying or doing "
                                           "something, it was cut off there", time.time()))
        self.turn: asyncio.Task | None = None
        self.runner: StepRunner | None = None
        self.running = Running(self.emit, self.monitors, lambda: (
            f"asked for with {self.words[0]}" if time.monotonic() - self.words[1] < 20 else ""))
        self.ns["stop"], self.ns["monitors"] = self.stop_any, self.all_running
        self.error_streak = 0
        self.look_streak = 0
        self.unanswered = ""  # what was heard last and taken as meant for someone else
        self.answered = False  # something was said after its output was there, or could have been
        self.chain: list[str] = []  # what was done for one event, over the turns its own output leads to
        self.images: tuple[float, list[dict]] = (0.0, [])  # shown once, never kept in the context
        self.lately: list[str] = []  # what it did of its own accord
        self.last_event = time.monotonic()
        self.turns_log = open(self.state / "turns.jsonl", "a")

    STANDING = re.compile(r"\b(whenever|(every|each|any|next) ?time|as soon as|(tell|warn|remind|wake|alert) me (when|if)|let me know (when|if))\b", re.I)

    WAIT = re.compile(r"\b(in|after|wait)\s+(?!the\s+(?:last|past)\b)(\w+[\s-]+){1,3}(sec|min|hour)|\bin (a moment|a while|a bit)\b", re.I)
    ENDS = re.compile(r"\b(stop\w*|enough|quit|cancel|end|no more|turn (it|that) off|faster|slower|quicker|instead|change\w*)\b", re.I)
    SETS = re.compile(r"\b(after|watch|stop|every|at|cron|on|background)\(")

    # ---- events -----------------------------------------------------------------
    def emit(self, priority: str, source: str, text: str) -> None:
        if source == "heard" and self.dances.is_a_lamp(text):
            priority, text = "low", f"another lamp, in what you do at the same time: {text}"  # not a person: nothing to stop for, nothing to answer
        self.events.put_nowait((priority, source, text, time.time(), time.monotonic()))

    def _line(self, src: str, text: str, at: float) -> str:
        if src == "heard" and self.unanswered and difflib.SequenceMatcher(None, text.lower(), self.unanswered.lower()).ratio() > 0.75:
            text += "\n(They say it again: you stayed silent, and it was meant for you. Answer now.)"
        if src == "heard" and re.search(r"\btime\b|\bhow (long|late)\b|\bo'?clock\b", text, re.I):
            text += f"\n(the clock says {clock()})"  # it misreads 16:54, and copies its own earlier mistakes
        if src == "heard" and self.ENDS.search(text) and (going := getattr(self, "running", None) and self.running.going()):
            text += "\n(In the background now: " + "; ".join(f"{d['name']} ({d['note'][:100]})" for d in going) + (
                f". stop(\"{going[0]['name']}\") ends it; to change it, write @background again under the same name.)")
        return f"[{time.strftime('%a %d %b %H:%M:%S', time.localtime(at))} {src}] {text}"

    def _add_pending(self, line: str) -> None:
        body = line.split("] ", 1)[-1]
        if self.pending and self.pending[-1].split("] ", 1)[-1].split(" (x")[0] == body:
            n = int(self.pending[-1].rsplit("(x", 1)[1][:-1]) + 1 if "(x" in self.pending[-1] else 2
            self.pending[-1] = f"{self.pending[-1].split(' (x')[0]} (x{n})"
            return
        self.pending.append(line)
        if len(self.pending) > 40:
            self.pending = [f"[...] ({len(self.pending) - 30} older notes dropped)"] + self.pending[-30:]

    async def event_loop(self) -> None:
        """low: kept for the next turn. high: a turn as soon as the current one has
        finished writing and acting. urgent (a person speaking): cut the current turn."""
        waiting: list[tuple[str, float, str]] = []
        while True:
            try:
                timeout = 0.05 if waiting else None
                ev = await asyncio.wait_for(self.events.get(), timeout)
            except asyncio.TimeoutError:
                ev = None
            if ev:
                prio, src, text, at, mono = ev
                if src != "moment":
                    self.last_event = time.monotonic()  # its own time counts as idle: compaction may run
                if prio == "high" and time.monotonic() - self.robot.said_by.get(src, -1e9) < 3:
                    prio = "low"  # the monitor said it itself: a turn would say it twice
                line = self._line(src, text, at)
                if prio == "low":
                    self._add_pending(line)
                    log("note", line)
                    continue
                log("WAKE" if prio == "high" else "URGENT", line)
                if src == "heard":
                    self.words = (text.removesuffix(" (to you)"), time.monotonic())
                if src in ("heard", "touched"):
                    self.robot.asked_at = time.monotonic()
                if src == "moment" and (waiting or self.acting()):
                    continue  # busy: not a free moment after all
                waiting.append((line, mono, src))
                if prio == "urgent" or (self.robot.unprompted and src not in ("moment", "result")):
                    await self.steer()
            if waiting and not self.acting():
                highs, waiting = waiting, []
                self.turn = asyncio.ensure_future(self.take_turn([h[0] for h in highs], highs[0][1],
                                                                  {h[2] for h in highs}))

    def acting(self) -> bool:
        return bool((self.turn and not self.turn.done()) or (self.runner and self.runner.busy))

    async def steer(self) -> None:
        """Cut the running turn and its actions, keeping what was written so far, and noting what of it was never done."""
        acting = self.acting()
        if self.turn and not self.turn.done():
            self.turn.cancel()
            try:
                await self.turn
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        if self.runner:
            self.runner.cancel()
            self.robot.hush()
            (now, rest), self.runner.left = self.runner.left, ("", "")  # told once
            if acting and (now or rest):  # the code stands in the context as if all of it had run
                self._add_pending(self._line("cut off", (f"under way when you were cut off: {now[:300]}\n" if now else "") + (
                    f"never ran, so it is not done (do it now only if it still fits):\n{rest[:600]}" if rest else ""), time.time()).strip())

    # ---- a turn -----------------------------------------------------------------------
    async def take_turn(self, highs: list[str], woke_at: float, sources: set[str] = frozenset()) -> None:
        robot = self.robot
        robot.unprompted = sources == {"moment"} or (sources == {"result"} and robot.unprompted)
        if sources == {"moment"}:
            highs = highs + [f"(your own time: a mime of one thought, not one you have just played, played with robot.move() and postures only, or `pass`. "
                             f"{'You may also say one short line. ' if robot.may_speak() else 'No say(), no gesture(), leave the light. '}"
                             f"Lately you did: {'; '.join(self.lately) or 'nothing'})"]
        if sources == {"moment"}:  # its eyes are open in its own time
            await robot.see(3, 4)
            pics, robot.frames = [f for f in robot.frames if f.get("jpeg")], []
            if pics:
                self.images = (time.monotonic(), pics)
                highs = highs + ["(what your camera saw in the last 3 s, oldest first)"]
        if sources != {"result"}:
            self.chain, self.answered = [], False
        said = self.robot.said[:]
        self.robot.said.clear()
        interrupted = [s for s in said if s.endswith("(interrupted)")]
        lines = self.pending + [f"[you were cut off while saying {s}]" for s in interrupted] + highs
        notes, self.pending = self.pending, []
        self.ctx.add_user("\n".join(lines))
        MAY_WATCH.set(False)  # in this turn only: @on is written by the slow model
        runner = self.runner = StepRunner(self.ns, self.robot, on_source=self._on_source, before=self.chain)
        first_say: list[float] = []
        out = ""
        t0 = time.monotonic()
        metrics = {"event_to_llm_ms": round((t0 - woke_at) * 1000), "tokens_in": self.ctx.tokens()}
        try:
            async for tok in self.llm.stream(self.ctx.system, self.with_images(), max_tokens=2500,
                                             stop=["\n```"]):
                out += tok
                runner.feed(tok)
                if runner.closed:  # prose after the code: not wanted, not waited for
                    break
                if not first_say and (runner.live or runner.busy):
                    first_say.append(time.monotonic())
            runner.finish()
            self.ctx.add_assistant(runner.code.strip())
        except asyncio.CancelledError:
            runner.cancel()
            self.ctx.add_assistant(runner.code.strip() + "\n# (cut off here: a person spoke)")
            raise
        except Exception as e:  # noqa: BLE001 - the LLM failed: say so, in character
            log("LLM failed:", e)
            runner.cancel()
            self.ctx.add_assistant(out.strip() + f"\n# (LLM error: {e})")
            await self.robot.say("Hmm, my head is a bit foggy. Say that again?")
            return
        finally:
            metrics |= {"ttft_ms": round(self.llm.last_ttft_ms or -1),
                        "first_action_ms": round((first_say[0] - woke_at) * 1000) if first_say else None,
                        "llm_ms": round((time.monotonic() - t0) * 1000), "out_chars": len(out),
                        "at": time.strftime("%Y-%m-%d %H:%M:%S"), "event": highs[-1][:160]}
            self.turns_log.write(json.dumps(metrics) + "\n")
            self.turns_log.flush()
            log("turn", metrics)
            code = runner.code.strip() or out.strip()  # as run, without the ``` marks
            if code.lower() in ("pass", ""):
                log("does nothing" + (": took it as not meant for the lamp" if "heard" in sources else ""))
            else:
                log("code\n" + code)
        await runner.wait()
        self.chain = self.chain + runner.did
        if runner.repeated:
            log("not done again:", "; ".join(runner.repeated)[:200])
        if "heard" in sources and runner.code.strip().lower() in ("pass", ""):
            if any(h.split("\n")[0].endswith('" (to you)') for h in highs):  # never silence for who typed or called by name
                self.emit("high", "result", SILENT)
            else:
                self.bus.publish("voice/passed", {}, kind="event")
            self.unanswered = next((h.split("] ", 1)[-1].split("\n")[0] for h in reversed(highs) if " heard] " in h[:40]), "")
        elif "heard" in sources:
            self.unanswered = ""
        if sources == {"moment"} and runner.code.strip().lower() in ("pass", "") and len(self.ctx.messages) > 1:
            del self.ctx.messages[-2:]  # nothing happened: leave no trace (the cached prefix is kept)
            self.ctx.save()
            self.pending = notes + self.pending
        if sources == {"moment"} and (did := re.findall(r"robot\.(\w+\([^)]*\))", re.sub(r"\s+", " ", runner.code))):
            self.lately = (self.lately + [f"{time.strftime('%H:%M')} {' '.join(did)[:160]}"])[-6:]
        wish = next((h for h in highs if " heard] " in h[:40] and (self.STANDING.search(h) or self.WAIT.search(h))), "")
        if wish and runner.code.strip().lower() not in ("pass", "") and not runner.errors and not self.SETS.search(runner.code):
            self.emit("high", "result", UNSET)  # words alone do nothing
        for name in unused_lookups(runner.code) if not runner.errors and not runner.cut else []:  # "Let me check", and no more
            value = self.ns.get(name)
            value = await value if isinstance(value, asyncio.Future) else value
            runner.printed.append(f"{name} = {value.in_full() if hasattr(value, 'in_full') else value}")
        # Like a tool result: what it printed and what failed come back as one event.
        say = re.compile(r"\bsay\(")
        after = re.findall(r"""\bsay\(\s*f?["'](.*)["']""", runner.code[runner.code.rfind("print("):])
        answered = bool(runner.printed) and sum(map(len, after)) > 45  # "Let me check my schedule." is no answer
        stuck = any("print(" in r for r in runner.repeated) and not self.answered and not any(map(say.search, runner.did))
        self.answered = self.answered or answered
        parts = (["printed:\n" + "\n".join(runner.printed)[:3000]] if runner.printed else []) + \
                (["(you have already answered: say only what is wrong or missing in it, else `pass`)"] if answered else []) + \
                (["(you have it now: answer in plain words from the text above and do the rest they asked for, the same call again brings nothing new)"]
                 if runner.printed and not answered else []) + \
                (["you have that output above, printing it again shows nothing new: answer from it now"]
                 if stuck and not runner.printed else []) + \
                (["error: " + "; ".join(runner.errors)[:500]] if runner.errors else []) + \
                ([UNHEARD] if runner.errors and "heard" in sources and not any(map(say.search, runner.did)) else [])
        if robot.frames:
            seen, robot.frames = robot.frames, []
            pics = [f for f in seen if f.get("jpeg")]
            if pics:
                self.images = (time.monotonic(), pics)
                parts.append(f"you looked: {len(pics)} pictures, oldest first, from {pics[0]['ago_s']} s ago to "
                             f"{pics[-1]['ago_s']} s ago (shown this once)")
            else:
                parts.append(f"you could not look: {seen[0].get('why')}")
        if parts:
            self.look_streak += 1
            self.emit("high" if self.look_streak <= 10 else "low", "result", "\n".join(parts))
        else:
            self.look_streak = 0
            robot.unprompted = False

    def with_images(self) -> list[dict]:
        """The messages, with fresh pictures on the last one for this request only: kept, six
        pictures would cost 500+ tokens in every later turn. Separate pictures in time order
        read better than one tiled picture (30/30 against 27/30)."""
        at, pics = self.images
        self.images = (0.0, [])
        msgs = self.ctx.messages
        if not pics or time.monotonic() - at > 15:
            return msgs
        content = [{"type": "text", "text": msgs[-1]["content"]}]
        content += [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": p["jpeg"]}}
                    for p in pics]
        return msgs[:-1] + [{"role": "user", "content": content}]

    def _on_source(self, name: str, source: str) -> None:
        if name in self.monitors.all:
            self.monitors.set_source(name, source)
        else:
            self.helpers[name] = source

    def tell_when_back(self, text: str) -> str:
        """Keep something to say until someone is at the lamp; survives restarts."""
        self.kept.append(f"{time.strftime('%H:%M')}: {text}")
        self.kept_file.write_text(json.dumps(self.kept, ensure_ascii=False))
        return "kept"

    def tell_kept(self) -> None:
        voice = self.robot.sense("voice/state") or {}
        if (self.kept and self.robot.someone_here() and not self.acting()
                and voice.get("state", "resting") == "resting"):
            text, self.kept = "\n".join(self.kept), []
            self.kept_file.write_text("[]")
            self.emit("high", "kept", f"someone is here now; you kept this to tell them:\n{text}")

    # ---- background work ---------------------------------------------------------------
    def idle(self) -> bool:
        voice = self.robot.sense("voice/state") or {}
        return (not self.acting() and not self.robot.speaking
                and voice.get("state", "resting") == "resting"
                and time.monotonic() - self.last_event > float(self.env.get("IDLE_S", 20)))

    def kernel_state(self) -> str:
        own = [f"{m.describe()}\n{m.source}" for n, m in self.monitors.all.items() if n not in DEFAULT_MONITORS]
        left = [f"{d['name']}, since {time.strftime('%a %d %b %H:%M', time.localtime(d['since']))}: {d['note']}" for d in self.running.left()]
        helpers = [s for n, s in self.helpers.items() if n not in self.monitors.all]
        return "\n\n".join(["## Your schedule: the timers and watches people asked you for. Asked about plans, reminders or the schedule, "
                            "this is it, with what was added or stopped since in the conversation"] + (own or ["(empty)"])
                           + (["## Running in the background: loops you started; stop(\"name\") ends one", *left] if left else [])
                           + ["## built-in monitors: " + ", ".join(n for n in self.monitors.all if n in DEFAULT_MONITORS)] + (["## helpers"] + helpers if helpers else []))

    def stop_any(self, name) -> bool:
        """A timer, a monitor, or a loop its code left running."""
        name = getattr(name, "__name__", name)
        if name not in self.monitors.all and self.running.stop(str(name)):
            self.emit("low", "stopped", f"{name}, which was running in the background")
            return True
        try:
            return self.monitors.stop_told(name)
        except ValueError as e:
            left = ", ".join(d["name"] for d in self.running.left())
            raise ValueError(f"{e}" + (f"; in the background: {left}" if left else "")) from None

    def all_running(self) -> list[dict]:
        return self.monitors.listing() + [{"name": d["name"], "kind": "background", "spec": d["note"]} for d in self.running.left()]

    async def show_running(self) -> None:
        """Which line is at work, for the control page; and the brain hears of what it left running."""
        last, at = None, 0.0
        while True:
            await asyncio.sleep(0.2)
            try:
                now = self.running.now(self.runner)
                if now != last or time.monotonic() - at > 1:
                    self.bus.publish("brain/running", now, kind="latest")
                    last, at = now, time.monotonic()
                for name in self.running.new():
                    self.emit("low", "running", f'{name} goes on in the background until you call stop("{name}")')
            except Exception as e:  # noqa: BLE001
                log("cannot tell what is running:", e)
                await asyncio.sleep(5)

    async def stops(self) -> None:
        async for m in self.bus.subscribe("brain/stop"):  # from the control page
            name = (m.data or {}).get("name")
            if (kept := self.monitors.all.get(name)) and kept.kind == "background":
                self.monitors.stop(name)
                self.emit("low", "stopped", f"{name}, from the control page")
                log("stopped in the background:", name)
            elif n := self.running.stop(tid=str((m.data or {}).get("id"))):
                self.emit("low", "stopped", f"{(m.data or {}).get('name')}, from the control page")
                log("stopped", n, "in the background:", (m.data or {}).get("name"))

    async def housekeeping(self) -> None:
        keepalive = float(self.env.get("KEEPALIVE_S", 120))  # the gateway kept idle sockets 4+ min
        last_warm = time.monotonic()
        nightly = Nightly(self.robot)
        while True:
            await asyncio.sleep(2)
            try:
                self.bus.publish("brain/monitors", {"monitors": self.monitors.shown(self.watcher.wishes),
                                                    "writing": [w.split("\n", 1)[0][:300] for w in self.watcher.open]}, kind="latest")
                self.tell_kept()
                if await nightly.look(self.idle()):
                    log("the body starts afresh, as once every night")
                if self.digesting and self.digesting.done():
                    if self.turn and not self.turn.done():
                        continue  # between turns only
                    done, self.digesting = self.digesting, None
                    if done.exception():
                        self.digest_after = time.monotonic() + 600  # e.g. the day's quota is used up: do not press
                    info = self.ctx.settle(done.result(), self.kernel_state())
                    log("compacted", self.deep.last, info)
                    await self.llm.warm(self.ctx.system, self.ctx.messages)
                    last_warm = time.monotonic()
                elif (not self.digesting and time.monotonic() > self.digest_after
                      and self.ctx.needs_compaction(self.idle())):
                    self.digest_after = time.monotonic() + 60  # if it fails: again in a minute
                    self.digesting = asyncio.ensure_future(self.digest())
                elif self.idle() and time.monotonic() - last_warm > keepalive:
                    await self.llm.warm(self.ctx.system, self.ctx.messages)  # keep TLS + cache warm
                    last_warm = time.monotonic()
            except Exception as e:  # noqa: BLE001
                log("housekeeping (remembering, keeping the model warm) failed, tried again later:", e)

    async def digest(self) -> dict:
        try:
            return await self.ctx.digest(self.deep)
        except Exception as e:  # noqa: BLE001
            if self.ctx.tokens() < self.ctx.hard_limit:
                raise
            log("DeepSeek failed, the context is full: the fast model writes a summary only:", type(e).__name__, e)
            return await self.ctx.digest(self.llm) | {"ops": []}

    async def install(self, code: str) -> list[str]:
        """Run monitor code outside a turn; returns what went wrong."""
        r = StepRunner(self.ns | {}, self.robot, on_source=self._on_source)  # its own copy: a turn may be running
        r.feed(code + "\n")
        r.finish()
        await r.wait()
        return r.errors

    async def load_kernel(self) -> None:
        """Bring back saved monitors (or the defaults on a first start)."""
        saved = self.monitors.saved_sources()
        before = self.state / "defaults_offered.json"  # until 2026-12-24 the built-in ones were saved too, and one that is missing was stopped
        if before.exists():
            offered = json.loads(before.read_text())
            saved = {n: s for n, s in saved.items() if n not in GONE} | {n: "" for n in offered if n in DEFAULT_MONITORS and n not in saved}
        self.monitors.off = {n for n, s in saved.items() if not s and n in DEFAULT_MONITORS} - {"heard"}  # "heard" cannot be stopped
        sources = {n: s for n, s in DEFAULT_MONITORS.items() if n not in self.monitors.off} | {n: s for n, s in saved.items() if s and n not in DEFAULT_MONITORS}
        for name, src in sources.items():
            if errors := await self.install(src):
                log(f"monitor {name} did not load: {errors}")
        self.monitors._save()
        before.unlink(missing_ok=True)
        self.ctx.kernel_state = self.kernel_state()
        self.ctx.system = self.ctx._system()
        log("kernel:", ", ".join(self.monitors.all))

    async def run(self) -> None:
        self.running.watch_over(asyncio.get_running_loop())
        self.robot.ends.listen("body/gesture")
        self.robot.ends.listen("voice/say_done")
        await self.load_kernel()
        self.watcher.resume()
        await asyncio.gather(self.event_loop(), self.housekeeping(), self.show_running(), self.stops(), self.first_warm(), self.dances.run())

    async def first_warm(self) -> None:
        """As the lamp is switched on the brain is up some seconds before the network."""
        said = None
        while True:
            try:
                await asyncio.wait_for(self.llm.warm(self.ctx.system, self.ctx.messages), 30)
                return log(f"ready: {self.ctx.tokens()} tokens of context, ttft {self.llm.last_ttft_ms or 0:.0f} ms")
            except Exception as e:  # noqa: BLE001
                if said != (said := type(e).__name__):
                    log("the model cannot be reached yet, tried again until it can:", said, e)
                await asyncio.sleep(2)


async def main() -> None:
    env = load_env(os.environ.get("BRAIN_ENV", str(HERE.parent / ".env"))) | dict(os.environ)
    brain = Brain(env)
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for s in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(s, stop.set)
    task = asyncio.ensure_future(brain.run())
    stopped = asyncio.ensure_future(stop.wait())
    await asyncio.wait({task, stopped}, return_when=asyncio.FIRST_COMPLETED)
    brain.bus.close()
    if not stopped.done():  # a brain without its loops looks alive and is not: out, and systemd starts it again
        log("the brain broke off:", repr(task.exception()))
        sys.exit(1)
    task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
