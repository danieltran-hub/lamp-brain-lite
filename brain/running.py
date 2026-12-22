"""Which line of the brain's code is running now: the reply, and what it left running beside it.

Nothing is traced: a waiting coroutine knows its own line, so looking costs nothing in between.

A task the brain's code makes, by create_task or any other way, is caught as asyncio makes it (`watch_over`).
It gets its function's name and is then kept like a monitor: listed, stopped by name, replaced when a later
reply starts the same again, told of when it breaks, and no more than MOST at a time. What it is not: kept
over a restart. Threads are not seen.
"""

from __future__ import annotations

import asyncio
import inspect
import time

from steps import REPLY, SOURCES, VALUE


def _steps(coro) -> list:
    """The frames of the brain's own code in a waiting coroutine, outermost first."""
    out = []
    while inspect.iscoroutine(coro):
        frame = coro.cr_frame
        if frame is None:
            break
        if frame.f_code.co_filename in SOURCES:
            out.append(frame)
        coro = coro.cr_await
    return out


def _function(frame) -> dict:
    """The function a frame is in, as it was written, and the line it is at."""
    code, first = SOURCES[frame.f_code.co_filename].code.splitlines(), frame.f_code.co_firstlineno
    end = first
    while end < len(code) and (not code[end].strip() or code[end][:1] in " \t"):
        end += 1
    return {"code": "\n".join(code[first - 1:end]).rstrip(), "line": frame.f_lineno - first + 1}


MOST = 5  # left running at a time
MOST_AT_ONCE = 20  # with those a reply is still waiting for


class Running:
    def __init__(self, emit=lambda *a: None, monitors=None, why=lambda: ""):
        self.emit, self.monitors, self.why = emit, monitors, why  # why: a note for a task that came without one
        self.tasks: dict[asyncio.Task, dict] = {}

    def watch_over(self, loop: asyncio.AbstractEventLoop) -> None:
        def make(loop, coro, **kw):
            mine = inspect.iscoroutine(coro) and coro.cr_code.co_filename in SOURCES and not VALUE.get()
            if mine and (len(self.left()) >= MOST or len(self.tasks) >= MOST_AT_ONCE):
                coro.close()
                raise RuntimeError(f"too much is running in the background already ({', '.join(d['name'] for d in self.tasks.values())}): "
                                   "stop(\"name\") one first")
            task = asyncio.Task(coro, loop=loop, **kw)
            if mine:
                self._adopt(task, coro.cr_code.co_name)
            return task
        loop.set_task_factory(make)

    def _adopt(self, task: asyncio.Task, base: str) -> None:
        reply = REPLY.get()
        for t, d in list(self.tasks.items()):
            if d["base"] == base and d["reply"] is not reply:  # the same again: the new one instead, not both
                self._end(t)
        name, n = base, 1
        while any(d["name"] == name for d in self.tasks.values()):
            n += 1
            name = f"{base}_{n}"
        self.tasks[task] = {"name": name, "base": base, "reply": reply, "since": time.time(), "told": False, "note": self.why()}
        task.add_done_callback(self._over)

    def _over(self, task: asyncio.Task) -> None:
        d = self.tasks.pop(task, None)
        if d and not task.cancelled() and (e := task.exception()) and self._left(d):
            self.emit("high", "result", f"error: {d['name']}, which ran in the background, broke and is over: {type(e).__name__}: {e}"[:400])

    def _end(self, task: asyncio.Task, tries: int = 5) -> None:
        self.tasks.pop(task, None)
        if not task.done() and tries:  # code that catches everything catches this too: once more
            task.cancel()
            asyncio.get_running_loop().call_later(0.5, self._end, task, tries - 1)

    @staticmethod
    def _left(d: dict) -> bool:
        """Whether its reply is over, so that nothing waits for it."""
        return d["reply"] is None or d["reply"].task.done()

    def left(self) -> list[dict]:
        return [d for d in self.tasks.values() if self._left(d)]

    def kept(self) -> dict[asyncio.Task, dict]:
        """What was made with @background, by task."""
        return {m.task: {"name": m.name, "note": m.spec, "since": m.started} for m in self.monitors.all.values()
                if m.kind == "background" and m.task} if self.monitors else {}

    def going(self) -> list[dict]:
        """All that goes on in the background, with its note."""
        return [*self.kept().values(), *self.left()]

    def loops(self) -> list[dict]:
        out = []
        for t, d in [*self.kept().items(), *self.tasks.items()]:
            frames = _steps(t.get_coro())
            if frames and not t.done():
                inner = next((f for f in reversed(frames) if f.f_code.co_name != "<module>"), frames[0])
                out.append({"id": str(id(t)), "name": d["name"], "note": d["note"], "since": d["since"]} | _function(inner))
        return out

    def new(self, after_s: float = 1) -> list[str]:
        """Names of what a reply left running, once each."""
        fresh = [d for d in self.left() if not d["told"] and time.time() - d["since"] > after_s]
        for d in fresh:
            d["told"] = True
        return [d["name"] for d in fresh]

    def stop(self, name: str | None = None, tid: str | None = None) -> int:
        """By its name, or its function's for all of that kind."""
        found = [t for t, d in self.tasks.items() if str(id(t)) == tid or name and name in (d["name"], d["base"])]
        for t in found:
            self._end(t)
        return len(found)

    def now(self, runner) -> dict:
        reply = None
        if runner and runner.code.strip():
            line = runner.at
            frames = _steps(runner.task.get_coro()) if not runner.task.done() else []
            here = [f for f in frames if SOURCES[f.f_code.co_filename] is runner]
            if here:
                line = here[-1].f_lineno
            going = not runner.task.done()
            reply = {"code": runner.code.rstrip()[:12000], "line": line if going or runner.cut or runner.errors else None,
                     "state": "running" if going else "cut" if runner.cut else "failed" if runner.errors else "done",
                     "error": runner.errors[0][:300] if runner.errors else ""}
        return {"reply": reply, "loops": self.loops()[:8]}
