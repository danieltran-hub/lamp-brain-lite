"""lamps-io: short text messages between all the lamps on one network. No lamp has to know another beforehand.

  lamps/send   {id, text, to?}                   to every lamp on this network, or meant for the one of that name
      ->
  lamps/sent   {id, to: [names], why?, others}   who has it: each lamp it is meant for says so. others: lamps heard of lately
  lamps/heard  {from, to, mine, text, hop, wake} what another lamp sent, once. mine: meant for this lamp, by name or as one of all; who listens
                                                 skips the rest. wake: worth a turn of the brain; else a note will do

With `data` beside the text it is for the lamps' own code, not for their brains (brain/invitations.py):
  lamps/send   {id, text, to?, data}   ->   lamps/signal {from, to, mine, text, data, late}      late: seconds under way, by both clocks

All of it goes over the one broadcast channel, also what is meant for one lamp: the others get it too, and skip it.

One UDP broadcast, said several times, as Wi-Fi does not repeat a lost one; a lamp heard before that has not said it has it also gets
it directly. Nothing is signed: whoever is on the network can send, under any name. So it is only ever text, on one line, cut short.

Lamps that answer each other would never end. `hop` counts the answers since a person spoke: from MOST_HOPS on they wake nobody.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import socket
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "brain"))
import settings  # noqa: E402
from bus import Bus  # noqa: E402
from lamps import MOST_CHARS, same_lamp  # noqa: E402

PORT = int(os.environ.get("LAMPS_PORT", "7756"))
TO = os.environ.get("LAMPS_TO", f"255.255.255.255:{PORT}")  # host:port, one or more with commas
NAME = os.environ.get("LAMPS_NAME") or socket.gethostname().split(".")[0]
ROUNDS, ROUND_S = 5, 0.25
MOST_HOPS = 3
ANSWER_S = 60  # what is sent this soon after a message is taken for an answer to it
MOST_SENT, MOST_WAKES, MOST_HEARD = 6, 6, 30  # a minute
MOST_SIGNALS, MOST_DATA = 30, 1000  # with data, a minute each way; and characters of it


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def line(text, most: int) -> str:
    """On one line and without control characters: it must not look like an event of the brain's own."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(text)).split())[:most]


class Minute:
    """No more than so many in a minute."""

    def __init__(self, most: int):
        self.most, self.at = most, []

    def room(self) -> bool:
        now = time.monotonic()
        self.at = [t for t in self.at if now - t < 60]
        if len(self.at) >= self.most:
            return False
        self.at.append(now)
        return True


class Lamps(asyncio.DatagramProtocol):
    def __init__(self, bus: Bus, name: str = NAME, port: int = PORT, to: str = TO):
        self.bus, self.name, self.port = bus, name, port
        self.to = [(h, int(p)) for h, _, p in (t.strip().rpartition(":") for t in to.split(","))]
        self.boot = secrets.token_hex(4)  # tells its own broadcasts, which come back, from those of others
        self.known: dict[tuple, tuple[float, str]] = {}  # addresses of lamps: when they were last heard, and their names
        self.had: dict[str, float] = {}  # messages that have come already
        self.got: dict[str, dict[tuple, str]] = {}  # message of ours: who has it
        self.answering = (0, -1e9)  # the hop of what was heard last, and when
        self.sends, self.wakes, self.hears = Minute(MOST_SENT), Minute(MOST_WAKES), Minute(MOST_HEARD)
        self.signals, self.signalled = Minute(MOST_SIGNALS), Minute(MOST_SIGNALS)

    # ---- the network -----------------------------------------------------------------------
    def connection_made(self, transport) -> None:
        self.net = transport

    def error_received(self, e) -> None:
        log("network:", e)

    def put(self, what: dict, *to) -> None:
        for at in to:
            self.net.sendto(json.dumps({"boot": self.boot, "name": self.name, "at": time.time()} | what, ensure_ascii=False).encode(), at)

    def datagram_received(self, data: bytes, addr) -> None:
        came = time.time()
        try:
            d = json.loads(data)
            if d["boot"] == self.boot:
                return
            name = re.sub(r"[^\w.-]", "", str(d["name"]))[:40] or addr[0]
            if "got" in d:
                if d["got"] in self.got:
                    self.got[d["got"]][addr] = name
                    self.know(addr, name)
            elif "text" in d:
                self.message(f"{d['boot']}.{d['id']}"[:80], str(d["id"])[:40], name, line(d["text"], MOST_CHARS), max(0, int(d.get("hop", 0))), addr,
                             line(d.get("to") or "", 40), d.get("data"), came - float(d["at"]) if "at" in d else None)
        except (ValueError, KeyError, TypeError, RecursionError):
            pass  # not from a lamp

    def know(self, addr, name: str) -> None:
        self.known[addr] = (time.monotonic(), name)
        while len(self.known) > 50:
            del self.known[min(self.known, key=self.known.get)]

    def message(self, key: str, mid: str, name: str, text: str, hop: int, addr, to: str = "", data=None, late=None) -> None:
        if not text or data is not None and (not isinstance(data, dict) or len(json.dumps(data)) > MOST_DATA):
            return
        mine = not to or same_lamp(to, self.name)
        if key not in self.had:
            if not (self.hears if data is None else self.signalled).room():
                return  # and no receipt: it was not taken in
            self.had[key] = time.monotonic()
            while len(self.had) > 200:
                del self.had[next(iter(self.had))]
            if data is not None:
                log(f"from {name} ({addr[0]}) to {to or 'all'}{'' if mine else ', not for this lamp'}: {text} {json.dumps(data)}, late {late}")
                self.bus.publish("lamps/signal", {"from": name, "to": to, "mine": mine, "text": text, "data": data, "late": late}, kind="event")
                self.confirm(mid, mine, name, addr)
                return
            quiet = settings.is_quiet(time.localtime().tm_hour, settings.current(self.bus))
            wake = mine and hop < MOST_HOPS and not quiet and self.wakes.room()
            if mine:
                self.answering = (hop, time.monotonic())
            log(f"from {name} ({addr[0]}) to {to or 'all'}, hop {hop}{'' if wake else ', only a note' if mine else ', not for this lamp'}: {text}")
            self.bus.publish("lamps/heard", {"from": name, "to": to, "mine": mine, "text": text, "hop": hop, "wake": wake}, kind="event")
        self.confirm(mid, mine, name, addr)

    def confirm(self, mid: str, mine: bool, name: str, addr) -> None:
        self.know(addr, name)
        if mine:
            self.put({"got": mid}, addr)

    # ---- the bus ---------------------------------------------------------------------------
    async def send(self, mid: str, text: str, to: str = "", data: dict | None = None) -> None:
        text, to = line(text, MOST_CHARS), line(to, 40)
        if not text or not (self.sends if data is None else self.signals).room():
            why = "too many messages within a minute" if text else "it was empty"
            log("not sent,", why)
            self.bus.publish("lamps/sent", {"id": mid, "to": [], "why": why, "others": []}, kind="event")
            return
        hop, at = self.answering
        what = {"id": mid, "to": to, "text": text, "hop": hop + 1 if time.monotonic() - at < ANSWER_S else 0}
        if data is not None:
            what["data"] = data
        has = self.got[mid] = {}
        for _ in range(ROUNDS):
            self.put(what, *{*self.to, *(a for a, (_, n) in self.known.items() if a not in has and (not to or same_lamp(to, n)))})
            await asyncio.sleep(ROUND_S)
        del self.got[mid]
        log(f"sent to {to or 'all'}, hop {what['hop']}, received by {', '.join(has.values()) or 'nobody'}: {text}")
        for a in [a for a, (t, _) in self.known.items() if a not in has and time.monotonic() - t > 3600]:
            del self.known[a]  # gone, or at another address
        self.bus.publish("lamps/sent", {"id": mid, "to": sorted(has.values()), "others": sorted({n for _, n in self.known.values()})}, kind="event")

    async def sending(self) -> None:
        doing = set()
        try:
            async for m in self.bus.subscribe("lamps/send"):
                d = m.data or {}
                t = asyncio.ensure_future(self.send(str(d.get("id") or secrets.token_hex(4))[:40], str(d.get("text") or ""), str(d.get("to") or ""), d.get("data")))
                doing.add(t)
                t.add_done_callback(doing.discard)
        finally:
            for t in doing:
                t.cancel()

    async def people(self) -> None:
        async for m in self.bus.subscribe("voice/heard"):
            if (m.data or {}).get("finished"):
                self.answering = (0, -1e9)  # what is sent now is a person's wish, not an answer

    async def leases(self) -> None:
        while True:
            self.bus.alive()
            await asyncio.sleep(1)

    async def run(self) -> None:
        await asyncio.get_running_loop().create_datagram_endpoint(lambda: self, local_addr=("0.0.0.0", self.port), allow_broadcast=True)
        log(f"lamps-io ready: {self.name}, port {self.port}")
        try:
            await asyncio.gather(self.sending(), self.people(), self.leases())
        finally:
            self.net.close()


if __name__ == "__main__":
    asyncio.run(Lamps(Bus("lamps")).run())
