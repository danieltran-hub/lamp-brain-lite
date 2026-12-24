"""Try a monitor before it goes live: its code, on a clock that jumps, against made-up hours. Nothing real happens.

    python trial.py < {"code", "states": {topic: data now}, "stories": [{"start"?, "minutes", "changes": [[s, topic, data]], "acts": n}]}

Prints a JSON list of what is wrong (empty: good). States are said again every second, as on the lamp.
A process of its own: a monitor that hangs cannot take the brain with it.
"""

from __future__ import annotations

import ast
import asyncio
import builtins
import datetime as dt
import json
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from monitors import Cron  # noqa: E402

MODULES = {"time", "datetime", "math", "random", "re", "json", "collections", "asyncio"}
KINDS = {"on", "every", "cron", "at", "after"}
STEADY_MIN = 30  # an unchanged world for this long ...
STEADY_ACTS = 3  # ... may make it act this often
ACTS = {"say", "gesture", "dance", "move", "look", "light", "light_off", "light_effect", "light_pixels", "set", "louder", "still", "publish"}


def check(code: str, topics: set[str], taken: set[str]) -> list[str]:
    """What can be seen without running it."""
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"SyntaxError: {e.msg} at line {e.lineno}"]
    bad = []
    for s in tree.body:
        name = getattr(s, "name", "")
        deco = s.decorator_list if isinstance(s, ast.AsyncFunctionDef) else []
        if len(deco) != 1 or not isinstance(deco[0], ast.Call) or getattr(deco[0].func, "id", "") not in KINDS:
            bad.append(f"line {s.lineno}: only async functions with one of @{', @'.join(sorted(KINDS))}(...) at the top level")
            continue
        if name in taken:
            bad.append(f"the name {name} belongs to a built-in monitor: take another")
        if deco[0].func.id == "on":
            for a in deco[0].args:
                if not isinstance(a, ast.Constant) or a.value not in topics:
                    bad.append(f"no topic {getattr(a, 'value', '?')!r}; have: {', '.join(sorted(topics))}")
    for n in ast.walk(tree):
        names = [a.name for a in n.names] if isinstance(n, ast.Import) else [n.module or ""] if isinstance(n, ast.ImportFrom) else []
        bad += [f"import {m} is not allowed; have: {', '.join(sorted(MODULES))}" for m in names if m.split(".")[0] not in MODULES]
    return bad


class Ready:
    """An answer that is there at once, awaited or not."""

    def __init__(self, value=None):
        self.value = value

    def __await__(self):
        return self.value
        yield

    def __str__(self):
        return str(self.value)


class World:
    def __init__(self, code: str, states: dict, start: float):
        self.now, self.start, self.states = start, start, dict(states)
        self.acts: list[tuple[float, str]] = []
        self.did: list[str] = []
        self.monitors: list[tuple[str, str, object, object]] = []
        exec(compile(code, "<monitor>", "exec"), self.namespace())  # noqa: S102 - this is what the trial is for

    def namespace(self) -> dict:
        world = self

        class Now(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(world.now, tz)

            today = now

        class Day(dt.date):
            @classmethod
            def today(cls):
                return cls.fromtimestamp(world.now)

        def module(real, **changed):
            m = types.ModuleType(real.__name__)
            m.__dict__.update({k: v for k, v in vars(real).items() if not k.startswith("__")} | changed)
            return m
        clock = module(time, time=lambda: self.now, monotonic=lambda: self.now, sleep=lambda s: None,
                       localtime=lambda t=None: time.localtime(self.now if t is None else t),
                       strftime=lambda f, t=None: time.strftime(f, t or time.localtime(self.now)))
        fake = {"time": clock, "datetime": module(dt, datetime=Now, date=Day),
                "asyncio": module(asyncio, sleep=lambda s, r=None: Ready(r))}

        def imports(name, *a, **k):
            return fake.get(name) or builtins.__import__(name, *a, **k)

        def act(what):
            def call(*a, **k):
                self.did.append(f"{what}{a if a else '()'}")
                return Ready("done")
            return call

        class Robot:
            def __getattr__(self, name):
                if name in ACTS:
                    return act(name)
                if name == "sleep":
                    return lambda s: Ready()
                if name == "see":
                    return lambda *a, **k: Ready("6 frames")
                raise AttributeError(f"robot has no {name}")

            def sense(self, topic, max_age_s=None):
                return world.states.get(topic)

            def someone_here(self):
                return bool((world.states.get("life/state") or {}).get("someone"))

        def kind(k):
            return lambda *spec: lambda fn: self.monitors.append((fn.__name__, k, spec, fn)) or fn
        ns = {k: kind(k) for k in KINDS}
        asks = types.SimpleNamespace(search=lambda *a: Ready("results"), read=lambda *a: Ready("a page"))
        return ns | {"__builtins__": vars(builtins) | {"__import__": imports}, "__name__": "kernel", "robot": Robot(),
                     "wake": act("wake"), "tell_lamps": act("tell_lamps"), "note": lambda text: None, "latest": lambda t, max_age_s=None: self.states.get(t),
                     "remember": lambda t: None, "stop": self.stop, "tell_when_back": act("tell_when_back"), "web": asks, "asyncio": fake["asyncio"],
                     "slow": types.SimpleNamespace(ask=act("slow.ask")), "weather": lambda *a: Ready("24 degrees with light rain")}

    def stop(self, name) -> None:
        name = getattr(name, "__name__", name)
        self.monitors[:] = [m for m in self.monitors if m[0] != name]

    async def call(self, fn, *args) -> None:
        self.did = []
        await fn(*args)
        if self.did:
            self.acts.append((self.now - self.start, " ".join(self.did)[:120]))

    async def live(self, minutes: float, changes: list) -> None:
        changes = sorted(changes, key=lambda c: c[0])
        due = {n: (spec[0] if k != "at" else self.at(spec[0])) for n, k, spec, _ in self.monitors if k in ("every", "after", "at")}
        crons = {n: Cron(spec[0]) for n, k, spec, _ in self.monitors if k == "cron"}
        for s in range(int(minutes * 60) + 1):
            self.now = self.start + s
            events = []
            while changes and changes[0][0] <= s:
                _, topic, data = changes.pop(0)
                if topic in self.states:
                    self.states[topic] = {**(self.states[topic] or {}), **data} if isinstance(data, dict) else data
                else:
                    events.append((topic, data))
            for name, k, spec, fn in self.monitors[:]:
                if k == "on":
                    for t in spec:
                        for topic, data in [(t, self.states[t])] if t in self.states else [e for e in events if e[0] == t]:
                            data = json.loads(json.dumps(data))
                            await self.call(fn, types.SimpleNamespace(topic=topic, data=data, header={}, source="trial"))
                elif k == "cron":
                    t = dt.datetime.fromtimestamp(self.now)
                    if t.second == 0 and crons[name].matches(t):
                        await self.call(fn)
                elif due[name] is not None and s >= due[name]:
                    due[name] = due[name] + max(1.0, spec[0]) if k == "every" else None
                    await self.call(fn)

    def at(self, when: str) -> float:
        t, now = str(when), dt.datetime.fromtimestamp(self.start)
        if len(t) <= 8:
            h, m, *s = map(int, t.split(":"))
            then = now.replace(hour=h, minute=m, second=s[0] if s else 0)
            return ((then - now).total_seconds()) % 86400
        return (dt.datetime.fromisoformat(t) - now).total_seconds()


def when(s: float) -> str:
    return f"{int(s // 60)}:{int(s % 60):02d}"


def play(code: str, states: dict, story: dict) -> list[tuple[float, str]]:
    start = dt.datetime.fromisoformat(story["start"]).timestamp() if story.get("start") else time.time()
    w = World(code, states, start)
    asyncio.run(w.live(min(float(story.get("minutes", 30)), 1500), list(story.get("changes", []))))
    return w.acts


def trial(code: str, states: dict, stories: list[dict]) -> list[str]:
    bad = []
    try:
        if "@on(" in code:
            acts = play(code, states, {"minutes": STEADY_MIN})
            if len(acts) > STEADY_ACTS:
                bad.append(f"nothing changed for {STEADY_MIN} minutes and it still acted {len(acts)} times, first at "
                           f"{', '.join(when(a[0]) for a in acts[:3])}: states are said again every second, act only on a change")
        for i, story in enumerate(stories, 1):
            acts, want = play(code, states, story), int(story["acts"])
            if len(acts) != want:
                bad.append(f"story {i}: it acted {len(acts)} times, not {want}: "
                           + ("; ".join(f"at {when(t)} {d}" for t, d in acts[:5]) or "never"))
    except Exception as e:  # noqa: BLE001
        bad.append(f"{type(e).__name__}: {e}")
    return bad


if __name__ == "__main__":
    d = json.load(sys.stdin)
    out, sys.stdout = sys.stdout, sys.stderr  # what the monitor prints is not the answer
    json.dump(trial(d["code"], d["states"], d["stories"]), out)
