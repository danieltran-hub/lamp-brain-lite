"""Lamps invite each other to do something at a certain time, over the messages between lamps (lamps-io). The words are for whoever reads along; the data
beside them is what counts, and code answers it, not the model: asked in words alone, a brain starts something of its own.

  invite {code, actions, version, start}   to all, or to one by name: what (actions.py), and when, by the clock on the wall
  yes {code, late} | no {code, why}        from each it is meant for; who says yes puts it on its schedule
  index {code, who, index}                 at once, to all, from the one who invited: it is 0 itself, the others 1, 2, ... as their yes comes in
  stop {code}                              from the one who invited: it is off for all; from another: one of two does not go on alone, more do

Everyone hears every index, so everyone knows how many they are. What is done gets the code, and may ask with it, when it begins, for its index and
num_participants: place(code). Who has no index stays out.

Every lamp's clock is set by the network, within a few ms of the others (1.5 ms between two, 2026-12-23), so a time said once is enough. When it is near, each
lamp turns it into its own crystal's time, which nobody corrects in the middle of a dance."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
from dataclasses import dataclass, field

import actions as acts
import settings

JOIN_S = 3.0  # to say yes and get an index: a message that is lost comes again, for 1.25 s, each way
MOST = 8  # lamps in one
CLOCKS_S = 0.2  # clocks further apart than this are not to be trusted, whatever they say; how long messages take blurs it


async def synced() -> bool:
    """Whether the network sets this lamp's clock."""
    try:
        p = await asyncio.create_subprocess_exec("timedatectl", "show", "-p", "NTPSynchronized", "--value",
                                                 stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        return (await asyncio.wait_for(p.communicate(), 3))[0].strip() == b"yes"
    except (OSError, asyncio.TimeoutError):
        return False


def crystal(at: float) -> float:
    """That time of the clock on the wall, by the clock that what is done keeps to (demo/duet.py)."""
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW) + at - time.time()


@dataclass
class Invitation:
    code: str
    actions: list
    start: float
    by: str
    to: str = ""
    row: dict = field(default_factory=dict)  # name: index, of all who are in
    no: dict = field(default_factory=dict)  # name: why
    joining: bool = False  # its own, and others may still say yes
    settled: asyncio.Event = field(default_factory=asyncio.Event)  # nobody else to wait for; or this lamp has its index
    off: asyncio.Event = field(default_factory=asyncio.Event)
    begun: bool = False
    task: asyncio.Task | None = None

    def __str__(self) -> str:
        return f"{acts.show(self.actions) or json.dumps(self.actions, ensure_ascii=False)[:300]} at {time.strftime('%H:%M:%S', time.localtime(self.start))}"

    def meets(self, start: float, actions: list) -> bool:
        return self.start - acts.ready(self.actions) < start + acts.length(actions) and start - acts.ready(actions) < self.start + acts.length(self.actions)


class Invitations:
    def __init__(self, robot, stage):
        """stage, dances.py: me() -> this lamp's name; version(actions) -> what it has of them, "" if nothing; alone() -> whether it dances by itself now;
        perform(actions, code, start, leads) -> 0 if done to the end; halt() ends that."""
        self.robot, self.stage = robot, stage
        self.all: dict[str, Invitation] = {}  # its own, and those it said yes to: its schedule

    def signal(self, words: str, to: str, what: str, code: str, **more) -> None:
        self.robot.bus.publish("lamps/send", {"id": secrets.token_hex(4), "text": words, "to": to,
                                              "data": {"act": what, "code": code} | more}, kind="event")

    def place(self, code: str) -> tuple[int, int] | None:
        """This lamp's index and num_participants, as they are now; None if it is not in."""
        inv, me = self.all.get(code), self.stage.me()
        return (inv.row[me], max(inv.row.values()) + 1) if inv and me in inv.row else None

    def busy(self) -> bool:
        return any(i.begun for i in self.all.values())

    # ---- this lamp invites ------------------------------------------------------------------
    async def send(self, actions: list, to: str = "", start: float | None = None) -> tuple[Invitation | None, str]:
        """What is now on the schedule, or why nothing is. start None: as soon as all can."""
        me, soonest = self.stage.me(), time.time() + JOIN_S + acts.ready(actions)
        for inv in self.all.values():  # another has just asked for the same
            if start is None and inv.by != me and inv.actions == actions and inv.meets(soonest, actions):
                return inv, ""
        if not self.stage.version(actions):
            return None, "it, or its song, is not on this lamp"
        if not await synced():
            return None, "this lamp's clock is not set by the network, so they could not begin together"
        start = max(start or 0, time.time() + JOIN_S + acts.ready(actions))
        if there := next((i for i in self.all.values() if i.meets(start, actions)), None):
            return None, f"at that time you already do {there} with {', '.join(n for n in there.row if n != me) or 'others'}"
        inv = Invitation(secrets.token_hex(4), actions, start, me, to, row={me: 0}, joining=True)
        self.all[inv.code] = inv
        self.signal("Who joins me?", to, "invite", inv.code, actions=actions, version=self.stage.version(actions), start=start)
        try:
            await asyncio.wait_for(inv.settled.wait(), JOIN_S)
        except asyncio.TimeoutError:
            pass
        except asyncio.CancelledError:
            self.all.pop(inv.code, None)
            self.signal("It is off.", "", "stop", inv.code)
            raise
        inv.joining = False
        if self.all.get(inv.code) is not inv:  # both asked at once, and it gave way
            return next(((i, "") for i in self.all.values() if i.by != me and i.meets(start, actions)), (None, "it was called off"))
        if len(inv.row) == 1:
            del self.all[inv.code]
            return None, "; ".join(f"{n} said no: {w}" for n, w in inv.no.items()) or f"{to or 'the other lamps'} did not answer, off or out of reach"
        inv.task = asyncio.ensure_future(self._run(inv))
        return inv, ""

    def call_off(self) -> int:
        """Everything on the schedule that has not begun."""
        off = [i for i in self.all.values() if not i.begun]
        for inv in off:
            self.signal("It is off.", "", "stop", inv.code)
            self._off(inv)
        return len(off)

    def _off(self, inv: Invitation) -> None:
        inv.off.set(), inv.settled.set()
        if not inv.begun:
            self.all.pop(inv.code, None)

    # ---- what other lamps say --------------------------------------------------------------------
    async def heard(self, m: dict) -> None:
        d, name = m.get("data") or {}, str(m.get("from"))
        what, code, me = d.get("act"), str(d.get("code") or ""), self.stage.me()
        if what == "invite" and code:
            return await self._invited(d, name, code, m.get("late"))
        if not (inv := self.all.get(code)):
            return
        if what == "yes" and inv.by == me:
            if abs(float(d["late"]) - float(m["late"])) / 2 > CLOCKS_S:
                inv.no[name] = "its clock is not the same as mine"
            elif inv.joining and len(inv.row) < MOST:
                index = inv.row.setdefault(name, len(inv.row))
                self.signal(f"{name}, you are number {index}.", "", "index", code, who=name, index=index)
        elif what == "no" and inv.by == me:
            inv.no[name] = str(d.get("why"))[:100]
            if inv.to:
                inv.settled.set()
        elif what == "index" and name == inv.by:
            inv.row[str(d["who"])] = int(d["index"])
            if d["who"] == me:
                inv.settled.set()
        elif what == "stop" and name in inv.row:
            if name != inv.by and len(inv.row) > 2:
                inv.no[name] = "stopped"
                return
            self._off(inv)
            if inv.begun:
                await self.stage.halt()
            else:
                self.robot.emit("low", "invitation", f"{name} called it off: {inv}")

    async def _invited(self, d: dict, name: str, code: str, late) -> None:
        try:
            actions, start, why = acts.check(d.get("actions")), float(d["start"]), ""
        except (ValueError, TypeError, KeyError) as e:
            return self.signal("I can't.", name, "no", code, why=f"it cannot do that: {e}"[:200])
        clock, version = await synced(), self.stage.version(actions)
        there = next((i for i in self.all.values() if i.meets(start, actions)), None)
        mine = there if there and there.joining and len(there.row) == 1 else None  # both ask at once: someone spoke to both
        if mine and mine.code < code:
            return  # the lower code stays; they hear ours too, and come
        if there and not mine:
            why = "it does something else then"
        elif version != d.get("version"):
            why = "it has another version of this" if version else "it does not know this"
        elif not clock or late is None:
            why = "its clock is not set by the network"
        elif not acts.ready(actions) < start - time.time() <= 24 * 3600 + 60:
            why = "it is too late for that"
        else:
            why = self._not_then(actions, start)
        if why:
            return self.signal("Not then.", name, "no", code, why=why)
        if mine:
            self._off(mine)
        inv = self.all[code] = Invitation(code, actions, start, name, row={name: 0})
        inv.task = asyncio.ensure_future(self._run(inv))
        self.signal("I'm in!", name, "yes", code, late=late)

    def _not_then(self, actions: list, start: float) -> str:
        """Asked when it is invited, and again when the time has come."""
        life, soon = self.robot.sense("life/state", 10) or {}, start - time.time() < 60
        return ("it is dancing already" if soon and self.stage.alone() else
                "it was asked to keep still" if soon and life.get("still") and acts.moves(actions) and (acts.show(actions) or acts.only_moves(actions)) else
                "it is its quiet hours" if settings.is_quiet(time.localtime(start).tm_hour, settings.current(self.robot.bus)) else "")

    # ---- the time has come --------------------------------------------------------------------------
    async def _run(self, inv: Invitation) -> tuple[bool, str]:
        """Whether it was done to the end, and with whom, or why not."""
        me = self.stage.me()
        leads = inv.by == me
        try:
            if not leads:
                try:
                    await asyncio.wait_for(inv.settled.wait(), JOIN_S + 2)
                except asyncio.TimeoutError:
                    return False, f"{inv.by} did not count this lamp in"
            far = inv.start - time.time() > 30
            if far:
                self.robot.emit("low", "invitation", f"on your schedule, {'you' if leads else inv.by} asked, it goes by itself: {inv}")
            while (left := inv.start - acts.ready(inv.actions) - time.time()) > 0 and not inv.off.is_set():
                try:
                    await asyncio.wait_for(inv.off.wait(), min(left, 30))  # looks at the clock again: it may have been set
                except asyncio.TimeoutError:
                    pass
            if inv.off.is_set():
                return False, "it was called off"
            if not leads and (why := self._not_then(inv.actions, inv.start)):
                self.signal("Not now.", "", "stop", inv.code)
                return False, why
            inv.begun = True
            index, num_participants = self.place(inv.code)
            others = ", ".join(n for n in inv.row if n != me)
            self.robot.emit("low", "invitation", f"you do this with {others}: {inv}; your index is {index}, num_participants={num_participants}; "
                            + ("you asked" if leads else f"{inv.by} asked") + "; it goes by itself, and what you hear meanwhile is them: no answer")
            try:
                failed = await self.stage.perform(inv.actions, inv.code, crystal(inv.start), leads)
            except Exception as e:  # noqa: BLE001
                failed = repr(e)
            if failed and not inv.off.is_set():
                self.signal("I had to stop.", "", "stop", inv.code)
            why = "another lamp stopped" if inv.off.is_set() else "it broke off here"
            self.robot.emit("low", "invitation", f"over, what you did with {others}" + (f", not to its end: {why}" if failed else ": done to the end"))
            return (False, why) if failed else (True, others)
        finally:
            self.all.pop(inv.code, None)
