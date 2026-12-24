"""`tell_lamps("...")`: a text message to every lamp on this network, or with a name to that one. The sending is lamps-io's; what others send comes back by
the monitor `other_lamps` (defaults.py)."""

from __future__ import annotations

import asyncio
import re
import secrets

from monitors import acted

MOST_CHARS = 400
WAIT_S = 4
ALL = {"", "all", "everyone", "everybody", "none", "lampx"}  # lamp-X: the prompt's word for a lamp's name, copied where none is known


def target(to) -> str:
    """The one lamp meant; empty: all."""
    to = str(to or "").strip()
    return "" if re.sub(r"[\W_]", "", to.lower()) in ALL else to


def same_lamp(a: str, b: str) -> bool:
    """lamp-1a2b, "Lamp 1A2B", 1a2b and lamp-1a2b.local are one lamp."""
    a, b = (re.sub(r"[\W_]", "", re.sub(r"\.local$", "", str(n).strip().lower())) for n in (a, b))
    return bool(a) and (a.removeprefix("lamp") or a) == (b.removeprefix("lamp") or b)


class Lamps:
    def __init__(self, bus, emit):
        self.bus, self.emit = bus, emit

    def tell(self, text: str, to: str = "") -> asyncio.Task:
        """Sent at once; await it for who has it. to: one lamp's name; empty: all."""
        text, to = str(text).strip(), target(to)
        if not text or len(text) > MOST_CHARS:
            raise ValueError(f"a message to the lamps is 1 to {MOST_CHARS} characters, this has {len(text)}")
        acted()
        mid, sub = secrets.token_hex(4), self.bus.subscribe("lamps/sent")
        self.bus.publish("lamps/send", {"id": mid, "text": text, "to": to}, kind="event")
        return asyncio.ensure_future(self._sent(sub, mid, text, to))

    async def _sent(self, sub, mid: str, text: str, to: str) -> str:
        why = "the part that talks with other lamps is not running"
        try:
            async with asyncio.timeout(WAIT_S):
                async for m in sub:
                    d = m.data or {}
                    if d.get("id") == mid:
                        if d.get("to"):
                            return "received by " + ", ".join(d["to"])
                        others = f"; lamps heard of lately: {', '.join(d['others'])}" if to and d.get("others") else ""
                        why = d.get("why") or (f"no lamp called {to!r} answered{others}" if to else "no other lamp answered")
                        break
        except TimeoutError:
            pass
        finally:
            sub.close()
        self.emit("high", "result", f"error: no lamp got your message {text[:80]!r}: {why}. Do not send the same again; if a person asked for it, tell them")
        return f"not received: {why}"
