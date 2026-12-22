"""`slow`: what the fast brain's code uses to hand work over. Each call only publishes a message."""

from __future__ import annotations

import asyncio
import secrets
import time


class SlowBrain:
    def __init__(self, bus, emit):
        self.bus, self.emit = bus, emit
        self.lately: dict[str, tuple[float, str]] = {}  # task: when, its id

    def ask(self, task: str, then: str = "") -> asyncio.Task:
        """Hand over a job; returns its id. The result wakes you later, with `then` beside it."""
        same = " ".join(str(task).lower().split())
        at, jid = self.lately.get(same, (-1e9, ""))
        if time.monotonic() - at < 60:  # a reply done over after an error asks again: one job is enough
            return asyncio.ensure_future(asyncio.sleep(0, jid))
        jid = secrets.token_hex(2)
        self.lately = {same: (time.monotonic(), jid)} | dict(list(self.lately.items())[:9])
        sub = self.bus.subscribe("slow/accepted")
        self.bus.publish("slow/ask", {"id": jid, "task": str(task), "then": str(then)}, kind="event")
        return asyncio.ensure_future(self._accepted(sub, jid))

    async def _accepted(self, sub, jid: str) -> str:
        try:
            async with asyncio.timeout(4):
                async for m in sub:
                    if (m.data or {}).get("id") == jid:
                        return jid
        except TimeoutError:
            self.emit("high", "slow", f"the slow brain did not take job {jid}: it is not running. Say so if you promised.")
        finally:
            sub.close()
        self.lately.clear()  # may be asked again
        return "not taken"

    def steer(self, text: str, id: str | None = None):  # noqa: A002
        """New guidance for the running job (or the one with this id)."""
        self.bus.publish("slow/steer", {"id": id, "text": str(text)}, kind="event")
        return _DONE

    def stop(self, id: str | None = None):  # noqa: A002
        self.bus.publish("slow/stop", {"id": id}, kind="event")
        return _DONE

    def jobs(self) -> list[dict]:
        m = self.bus.latest("slow/state", 5000)
        return (m.data or {}).get("jobs", []) if m else []


class _Done:
    def __await__(self):
        return iter(())


_DONE = _Done()
