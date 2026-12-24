"""Monitors: small programs the brain writes that watch the robot and raise events.

In the brain's code (the same persistent namespace as its steps):

    @on("controls/touch")                 # one or more bus topics
    async def touched(m):                 # m.data is the payload, m.topic the topic
        wake("someone touched my head")   # high priority: the brain takes a turn now

    @every(60)                            # seconds
    async def air():
        t = latest("air/state")
        if t and t["temperature_c"] > 30: note(f"warm in here: {t['temperature_c']}C")

    @cron("30 7 * * 1-5")                 # min hour day month weekday (local time)
    async def morning(): wake("weekday 7:30: time to greet")

note(text) appends to the brain's context without waking it (low priority).
wake(text) wakes the brain to decide the next step (high priority).
A monitor defined again with the same name replaces the old one; stop("name") ends it.
All of these are written by the slow model (watch.py): the fast one says in words what it wants. Itself it has only
after(seconds, "what to do then"): a message it gets back at that time; and for what goes on from now on,
    @background("changes the colour every 3 s, until they say stop")     # the note is for itself, later
    async def colours(): while True: ...
One that wakes, speaks or moves too often is stopped, and the brain is told.
Sources are saved, so monitors come back after a restart or a compaction.
"""

from __future__ import annotations

import asyncio
import contextvars
import datetime as dt
import inspect
import json
import os
import re
import time
import traceback
from dataclasses import dataclass, field
from typing import Any, Callable


CURRENT = contextvars.ContextVar("monitor", default="brain")
MAY_WATCH = contextvars.ContextVar("may_watch", default=True)  # False in the fast brain's own turns
LOOP: contextvars.ContextVar = contextvars.ContextVar("loop", default=None)  # the @background this code runs in
ACTED: set[str] = set()  # monitors that woke the brain, spoke or moved during their present run
MOST_A_MINUTE = 6  # on the same news over and over: it runs away
MOST_NEWS_A_MINUTE = 20  # each time on something new: people do play with the light


MOST_BACKGROUND = 5  # loops at a time
SOON_S = 60  # a wait this short is a promise for a moment: it cuts in, and comes a second early, as the first sound takes one


class Name(str):
    """What after(...) gives back; awaiting it does no harm."""

    def __await__(self):
        return self
        yield


def acted() -> None:
    ACTED.add(CURRENT.get())


@dataclass
class Monitor:
    name: str
    kind: str  # on | every | cron | at | background
    spec: Any
    fn: Callable
    source: str = ""
    task: asyncio.Task | None = None
    fired: int = 0
    errors: int = 0
    acted: int = 0  # woke the brain, spoke or moved
    last_acted: float = 0.0
    last_error: str = ""
    started: float = field(default_factory=time.time)
    acts: list[tuple[float, str]] = field(default_factory=list)  # when, and on what news

    def describe(self) -> str:
        spec = (", ".join(self.spec) if self.kind == "on" else
                time.strftime("%a %d %b %Y %H:%M:%S", time.localtime(self.spec)) if self.kind == "at"
                else self.spec)
        err = f", {self.errors} errors (last: {self.last_error})" if self.errors else ""
        return f"{self.name}: @{self.kind}({spec}) fired {self.fired}x{err}"


def _cron_field(text: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in text.split(","):
        body, _, step = part.partition("/")
        step_n = int(step) if step else 1
        if body == "*":
            a, b = lo, hi
        elif "-" in body:
            a, b = map(int, body.split("-"))
        else:
            a = b = int(body)
        out.update(range(a, b + 1, step_n))
    return out


class Cron:
    def __init__(self, expr: str):
        f = expr.split()
        if len(f) != 5:
            raise ValueError("cron needs 5 fields: min hour day month weekday")
        self.expr = expr
        self.minute, self.hour = _cron_field(f[0], 0, 59), _cron_field(f[1], 0, 23)
        self.day, self.month = _cron_field(f[2], 1, 31), _cron_field(f[3], 1, 12)
        self.weekday = {d % 7 for d in _cron_field(f[4], 0, 7)}  # 0 and 7 are Sunday

    def matches(self, t: dt.datetime) -> bool:
        return (t.minute in self.minute and t.hour in self.hour and t.day in self.day
                and t.month in self.month and (t.isoweekday() % 7) in self.weekday)

    def next_after(self, t: dt.datetime) -> dt.datetime:
        t = t.replace(second=0, microsecond=0) + dt.timedelta(minutes=1)
        for _ in range(366 * 24 * 60):
            if self.matches(t):
                return t
            t += dt.timedelta(minutes=1)
        raise ValueError(f"cron {self.expr!r} never fires")


class Monitors:
    def __init__(self, bus, emit: Callable[[str, str, str], None], store: str, builtin=()):
        self.builtin = set(builtin)
        self.off: set[str] = set()  # built-in ones that were stopped
        self.on_runaway: Callable[[str, str], bool] = lambda name, what: False  # True: it is being made again
        self.bus = bus
        self.emit = emit  # emit(priority, source, text)
        self.store = store
        self.all: dict[str, Monitor] = {}
        self._defining_source: dict[str, str] = {}

    # ---- the API the brain's code sees ------------------------------------
    def api(self) -> dict:
        return {"on": self.on, "every": self.every, "cron": self.cron, "after": self.after,
                "at": self.at, "background": self.background, "stop": self.stop_told,
                "wake": self.wake,
                "note": lambda text: self.emit("low", CURRENT.get(), str(text)),
                "latest": self.latest, "monitors": self.listing}

    def wake(self, text: str, interrupt: bool = False) -> None:
        acted()
        if m := LOOP.get():
            if self.all.get(m.name) is not m:
                return  # stopped, and not gone yet
            now = time.monotonic()
            m.acts = [a for a in m.acts if now - a[0] < 60] + [(now, "")]
            m.acted, m.last_acted = m.acted + 1, time.time()
            if len(m.acts) > MOST_A_MINUTE:
                self.emit("high", "error", f"{m.name}, in the background, woke you {len(m.acts)} times within a minute and was stopped: "
                                           "tell them in one sentence, and ask whether they still want it")
                self.stop(m.name)
                return
        self.emit("urgent" if interrupt else "high", CURRENT.get(), str(text))

    def latest(self, topic: str, max_age_s: float | None = None):
        m = self.bus.latest(topic, None if max_age_s is None else int(max_age_s * 1000))
        return m.data if m else None

    def background(self, note: str):
        """A function that goes on beside everything else, from now until it ends or is stopped."""
        if not isinstance(note, str) or not note.strip():
            raise ValueError('leave yourself a note: @background("what it does, and until when")')

        def start(fn):
            if not inspect.iscoroutinefunction(fn):
                raise ValueError(f"{getattr(fn, '__name__', fn)} never waits, so nothing else could run: async def, with await robot.sleep(...) in its loop")
            going = [n for n, m in self.all.items() if m.kind == "background" and n != fn.__name__]
            if len(going) >= MOST_BACKGROUND:
                raise ValueError(f"{len(going)} run in the background already, stop one first: {', '.join(going)}")
            if fn.__name__ in self.builtin:
                raise ValueError(f"{fn.__name__} is built in and stays: take another name")
            self._add(Monitor(fn.__name__, "background", note.strip()[:300], fn))

            async def started(*_, **__):
                """It runs already: calling it as well changes nothing."""
            started.__name__ = fn.__name__
            return started
        return start

    def on(self, *topics: str):
        self._slow_only("on")
        return lambda fn: self._add(Monitor(fn.__name__, "on", list(topics), fn))

    @staticmethod
    def _slow_only(what: str) -> None:
        if not MAY_WATCH.get():
            raise ValueError(f'you do not write @{what} yourself; say it in words: watch("when, and what to do then"). '
                             'Only a wait is yours: after(seconds, "what to do then")')

    def every(self, seconds: float):
        self._slow_only("every")
        return lambda fn: self._add(Monitor(fn.__name__, "every", float(seconds), fn))

    def cron(self, expr: str):
        self._slow_only("cron")
        Cron(expr)  # validate now, so a bad expression fails in the brain's step
        return lambda fn: self._add(Monitor(fn.__name__, "cron", expr, fn))

    def after(self, seconds: float, message: str = "", name: str = ""):
        """One shot, `seconds` from now; then the monitor is gone. With a message: the fast brain's own timer."""
        seconds = float(seconds)
        due = time.time() + seconds
        if message:
            return self._remind(due - (1 if 2 <= seconds <= SOON_S else 0), str(message), seconds <= SOON_S, name)
        if not MAY_WATCH.get():
            raise ValueError('write it as after(seconds, "what to do then"), no function')
        return lambda fn: self._add(Monitor(fn.__name__, "at", due, fn))

    def _remind(self, due: float, message: str, soon: bool, name: str) -> Name:
        words = re.findall(r"[a-z0-9]+", (name or message).lower())
        base = name = re.sub(r"^(?=\d|$)", "t_", "_".join(words[:5]))
        n = 1
        while name in self.builtin or name in self.all and message not in self.all[name].source:
            n += 1
            name = f"{base}_{n}"

        async def fn():
            self.wake(message, interrupt=soon)
        fn.__name__ = name
        self._add(Monitor(name, "at", due, fn))
        self.set_source(name, f'@after(0)\nasync def {name}():\n    wake({message!r}, interrupt={soon})')
        self.emit("low", "timer", f"{name} is set for {time.strftime('%a %d %b %H:%M:%S', time.localtime(due))}")
        return Name(name)

    def at(self, when: str):
        """One shot at a local time: "17:30" (today, or tomorrow if past) or
        "2026-12-24 08:00"."""
        self._slow_only("at")
        now = dt.datetime.now()
        if isinstance(when, (int, float, dt.datetime)):
            t = when if isinstance(when, dt.datetime) else dt.datetime.fromtimestamp(when)
        elif when.startswith("+") and when[1:-1].isdigit() and when[-1] in "smh":  # "+10m"
            t = now + dt.timedelta(seconds=int(when[1:-1]) * {"s": 1, "m": 60, "h": 3600}[when[-1]])
        elif len(when) <= 8:
            h, mi, *sec = map(int, when.split(":"))
            t = now.replace(hour=h, minute=mi, second=sec[0] if sec else 0, microsecond=0)
            if t <= now:
                t += dt.timedelta(days=1)
        else:
            t = dt.datetime.fromisoformat(when)
        return lambda fn: self._add(Monitor(fn.__name__, "at", t.timestamp(), fn))

    def stop(self, name: str) -> bool:
        name = getattr(name, "__name__", name)
        if name not in self.all:
            raise ValueError(f"no monitor {name!r}, nothing was stopped; have: {', '.join(self.all)}")
        if name == "heard" and "heard" in self.builtin:
            raise ValueError("heard is how you hear people: it stays. To stop listening: robot.set(mic=False)")
        m = self.all.pop(name)
        if m.task:
            m.task.cancel()
        if name in self.builtin:
            self.off.add(name)
        self._save()
        return True

    def stop_told(self, name: str) -> bool:
        """What the brain calls: it reads afterwards what it stopped, so a wrong one is noticed."""
        done = self.stop(name)
        left = ", ".join(n for n in self.all if n not in self.builtin) or "nothing"
        self.emit("low", "stopped", f"{getattr(name, '__name__', name)} (still running for people: {left})")
        return done

    def listing(self) -> list[dict]:
        """What was set for people; the built-in ones say nothing to them."""
        when = lambda m: time.strftime("%a %d %b %Y %H:%M:%S", time.localtime(m.spec)) if m.kind == "at" else m.spec  # noqa: E731
        return [{"name": m.name, "kind": m.kind, "spec": when(m), "fired": m.fired, "errors": m.errors,
                 "last_error": m.last_error} for m in self.all.values() if m.name not in self.builtin]

    def shown(self, wishes: dict[str, str]) -> list[dict]:
        """For the control page."""
        return [{"name": m.name, "kind": m.kind, "spec": m.spec, "builtin": m.name in self.builtin, "wish": wishes.get(m.name, "").split("\n", 1)[0][:300],
                 "code": "" if m.name in self.builtin else m.source[:2000], "acted": m.acted, "last_acted": round(m.last_acted),
                 "since": round(m.started), "errors": m.errors, "last_error": m.last_error} for m in self.all.values()]

    # ---- running -----------------------------------------------------------
    def set_source(self, name: str, source: str) -> None:
        """Called by the step runner after a def runs, with the def's source text."""
        if name in self.all:
            self.all[name].source = source
            self._save()

    def _add(self, m: Monitor) -> Callable:
        old = self.all.pop(m.name, None)
        if old and old.task:
            old.task.cancel()
        self.all[m.name] = m
        m.task = asyncio.ensure_future(self._run(m))
        return m.fn

    async def _call(self, m: Monitor, *args) -> None:
        CURRENT.set(m.name)
        LOOP.set(None)
        ACTED.discard(m.name)
        try:
            m.fired += 1
            async with asyncio.timeout(10):  # wait_for makes a task of it on Python 3.11, which then looks like one of the brain's own
                await m.fn(*args)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            m.errors += 1
            m.last_error = f"{type(e).__name__}: {e}"[:160]
            if m.errors in (1, 10, 100):  # tell the brain, without flooding it
                tb = traceback.format_exc(limit=1).strip().splitlines()[-1]
                self.emit("low", "error", f"monitor {m.name} failed ({m.errors}x): {tb}")
        if m.name in ACTED:
            m.acted, m.last_acted = m.acted + 1, time.time()
        if m.name in ACTED and m.name not in self.builtin:
            now = time.monotonic()
            news = json.dumps(args[0].data, default=str)[:200] if args else ""
            m.acts = [a for a in m.acts if now - a[0] < 60] + [(now, news)]
            same = sum(a[1] == news for a in m.acts)
            if (same > MOST_A_MINUTE or len(m.acts) > MOST_NEWS_A_MINUTE) and self.all.get(m.name) is m:
                seen = "; ".join(f"{t - now:.0f} s: {n}" for t, n in m.acts[-6:])
                if not self.on_runaway(m.name, f"it acted {len(m.acts)} times within a minute, on: {seen}"):
                    self.emit("high", "error", f"monitor {m.name} went off {len(m.acts)} times within a minute and was stopped: "
                                               "tell them in one sentence, and ask whether they still want it")
                self.stop(m.name)

    async def _run(self, m: Monitor) -> None:
        if m.kind == "on":
            subs = [self.bus.subscribe(t) for t in m.spec]
            try:
                queue: asyncio.Queue = asyncio.Queue()

                async def pump(s):
                    async for msg in s:
                        await queue.put(msg)
                pumps = [asyncio.ensure_future(pump(s)) for s in subs]
                try:
                    while True:
                        await self._call(m, await queue.get())
                finally:
                    for p in pumps:
                        p.cancel()
            finally:
                for s in subs:
                    s.close()
        elif m.kind == "background":
            CURRENT.set(m.name)
            LOOP.set(m)
            m.fired += 1
            try:
                await m.fn()
            except Exception as e:  # noqa: BLE001
                self.emit("high", "result", f"error: {m.name}, which ran in the background, broke and is over: {type(e).__name__}: {e}"[:400])
            if self.all.get(m.name) is m:
                del self.all[m.name]
                self._save()
        elif m.kind == "every":
            while True:
                await asyncio.sleep(max(0.05, m.spec))
                await self._call(m)
        elif m.kind == "at":
            await asyncio.sleep(max(0.0, m.spec - time.time()))
            await self._call(m)
            if self.all.get(m.name) is m:
                del self.all[m.name]
                self._save()
        elif m.kind == "cron":
            c = Cron(m.spec)
            while True:
                now = dt.datetime.now()
                await asyncio.sleep((c.next_after(now) - now).total_seconds())
                await self._call(m)

    # ---- persistence ---------------------------------------------------------
    def _save(self) -> None:
        data = {n: "" for n in sorted(self.off)}
        for n, m in self.all.items():
            if not m.source or n in self.builtin:
                continue
            src = m.source
            if m.kind == "at":  # a countdown is kept as the moment it is due
                due = dt.datetime.fromtimestamp(m.spec).isoformat(sep=" ", timespec="seconds")
                src = re.sub(r"^@(after|at)\(.*?\)\s*$", f'@at("{due}")', src, count=1, flags=re.M)
            data[n] = src
        tmp = self.store + ".new"
        with open(tmp, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self.store)

    def saved_sources(self) -> dict[str, str]:
        try:
            with open(self.store) as f:
                return json.load(f)
        except (FileNotFoundError, ValueError):
            return {}
