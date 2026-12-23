"""How lamps start at the same moment. One invites; each other answers when it will be ready to start, by its own clock, and what its clock says
now; the first works out how the clocks differ (from the quickest of many answers: slow Wi-Fi is what makes the error) and confirms. Then each
starts by its own clock, and nothing has to arrive in time any more. With more than two, the one that is ready last says when; whoever does not
answer is left out, and each is told its place among those who did. Those are found by calling to the whole network: whoever is of the same troupe and
free says so, and where in the row it stands. The clocks are still compared one by one, straight: a broadcast is held back for sleeping radios, and lost
more often. Only the partner is listened to, and who calls the troupe."""
import asyncio
import json
import secrets
import socket
import time

PORT = 7755


def now() -> float:
    """The crystal itself: time servers pull at every other clock (between two lamps that was 11 ms in 25 s)."""
    return time.clock_gettime(time.CLOCK_MONOTONIC_RAW)


class Meeting(asyncio.DatagramProtocol):
    def __init__(self, troupe=None):
        self.known, self.got, self.troupe = set(), asyncio.Queue(), troupe

    def datagram_received(self, data, addr):
        at = now()
        try:
            d = json.loads(data)
            if self.troupe and (d.get("troupe") == self.troupe or "here" in d):
                self.known.add(addr[0])
            if addr[0] in self.known:
                self.got.put_nowait((at, addr, d))
        except (ValueError, AttributeError):
            pass


async def _address(name: str) -> tuple[str, int]:
    host, _, port = name.partition(":")
    return (await asyncio.get_running_loop().getaddrinfo(host, None, family=socket.AF_INET))[0][4][0], int(port or PORT)


async def _open(partner: str | None, port: int, troupe: str | None = None):
    transport, m = await asyncio.get_running_loop().create_datagram_endpoint(lambda: Meeting(troupe), local_addr=("0.0.0.0", port), allow_broadcast=True)
    to, m.close = None, transport.close
    try:
        if partner:
            to = await _address(partner)
            m.known.add(to[0])
    except OSError:  # its name is not known: it is off
        if not troupe:
            transport.close()
            raise
    m.send, m.at = lambda what, addr=None: transport.sendto(json.dumps(what).encode(), addr or to), to
    return m


def _everywhere() -> list[tuple[str, int]]:
    return [("255.255.255.255", PORT)]


async def _next(m, seconds: float):
    try:
        return await asyncio.wait_for(m.got.get(), max(0.001, seconds))
    except asyncio.TimeoutError:
        return None


async def _ask(m, partner: str, dance: str, patience: float) -> tuple[str, float, float, dict]:
    """The key of this invitation, the start the other proposes, by this lamp's clock, and how far its clock is ahead of ours."""
    key, best, answers, end, n = secrets.token_hex(4), None, 0, now() + patience, 0
    while answers < 40 and now() < end:
        n += 1
        m.send({"invite": dance, "key": key, "n": n, "sent": now()})
        wait = now() + (0.04 if answers else 0.4)
        while got := await _next(m, wait - now()):
            at, _, d = got
            if d.get("key") == key and d.get("busy"):
                raise TimeoutError(f"{partner} is dancing already")
            if d.get("key") != key or "start" not in d:
                continue
            answers += 1
            trip = (at - d["sent"]) - (d["left"] - d["came"])
            ahead = ((d["came"] - d["sent"]) + (d["left"] - at)) / 2  # their clock less ours
            if best is None or trip < best[0]:
                best = (trip, ahead, d["start"])
        if best and best[2] - best[1] - now() < 2.0:
            break
    if best is None:
        raise TimeoutError(f"{partner} did not answer")
    if answers < 10:  # one slow answer says little about the clocks
        raise TimeoutError(f"{partner} answered only {answers} times: too few to start together")
    return key, best[2] - best[1], best[1], {"answers": answers, "quickest_ms": round(best[0] * 1000, 1), "clocks_differ_s": best[1], "at": m.at}


async def _confirm(m, partner: str, key: str, start: float, told: dict) -> None:
    while now() < start - 0.5:  # until it says it knows
        m.send({"confirm": key, **told})
        got = await _next(m, 0.1)
        if got and got[2].get("confirmed") == key:
            return
    raise TimeoutError(f"{partner} did not hear the confirmation")


async def invite(partner: str, dance: str, patience: float = 30, port: int = 0) -> tuple[float, dict]:
    """The start, by this lamp's clock. Raises TimeoutError if the partner does not answer, or not in time to be sure."""
    m = await _open(partner, port)
    try:
        key, start, _, how = await _ask(m, partner, dance, patience)
        await _confirm(m, partner, key, start, {})
        return start, how
    finally:
        m.close()


async def call(troupe: str, seconds: float = 2.0) -> dict[str, tuple[str, float]]:
    """Asks the whole network who dances. Again and again: Wi-Fi does not repeat a lost broadcast. {address: (name, spot)}"""
    m, key, here, end = await _open(None, 0, troupe), secrets.token_hex(4), {}, now() + seconds
    try:
        while now() < end:
            for to in _everywhere():
                m.send({"call": key, "troupe": troupe}, to)
            wait = now() + 0.12
            while got := await _next(m, wait - now()):
                _, addr, d = got
                if d.get("here") == key:
                    here["%s:%d" % addr] = (str(d["name"])[:60], float(d["spot"]))
        return here
    finally:
        m.close()


async def gather(dance: str, me: str, spot: float, troupe: str, patience: float = 4) -> tuple[float, int, int, dict]:
    """Calls everyone and invites whoever is there. The start, by this lamp's clock: when the last of them is ready; its place among those who come, from 0,
    by their spots; how many they are; and how it went."""
    async def ask(at):
        m = await _open(at, 0)
        try:
            return m, *await _ask(m, here[at][0], dance, patience)
        except BaseException:
            m.close()
            raise
    here = {at: who for at, who in (await call(troupe)).items() if who[0] != me}
    said = dict(zip(here, await asyncio.gather(*map(ask, here), return_exceptions=True)))
    how = {here[at][0]: a[4] if isinstance(a, tuple) else str(a) or repr(a) for at, a in said.items()}
    said = {at: a for at, a in said.items() if isinstance(a, tuple)}
    try:
        if not said:
            raise TimeoutError("; ".join(str(a) for a in how.values()) or "none of the other lamps answered")
        start = max(a[2] for a in said.values())
        row = sorted([(spot, me, None), *((here[at][1], here[at][0], at) for at in said)], key=lambda x: x[:2])
        place = {at: n for n, (_, _, at) in enumerate(row)}
        sure = await asyncio.gather(*(_confirm(m, here[at][0], key, start, {"start": start + ahead, "place": place[at], "of": len(row)})
                                      for at, (m, key, _, ahead, _) in said.items()), return_exceptions=True)
        for at, failed in zip(said, sure):
            if failed:  # its place stays empty: the others have been told theirs
                how[here[at][0]] = repr(failed)
        if all(sure):
            raise TimeoutError("none of the other lamps heard the confirmation")
        return start, place[None], len(row), how
    finally:
        for m, *_ in said.values():
            m.close()


async def answer(partner: str | None, ready_in: float = 6.0, patience: float = 60, port: int = PORT, me="", spot=0.0, troupe=None) -> tuple[float, str, dict]:
    """Waits to be invited, by the partner or by who calls the troupe; the start, by this lamp's clock, the dance, and who asked ("by"), and its place, if there may be more than two. Raises TimeoutError if
    nobody asks, or does not confirm."""
    m = await _open(partner, port, troupe)
    key, start, dance, sure, told = None, None, "", 0.0, {}
    try:
        end = now() + patience
        while now() < (end if start is None else start - 0.3):
            if sure and now() > sure + 0.6:  # it has heard that we know
                break
            got = await _next(m, 0.2)
            if not got:
                continue
            at, addr, d = got
            if "call" in d and not sure:
                m.send({"here": d["call"], "name": me, "spot": spot, "troupe": troupe}, addr)
            elif "invite" in d:
                if d["key"] != key and not sure:
                    key, dance, start = d["key"], d["invite"], at + ready_in  # said once, and kept to
                if d["key"] == key and not sure:
                    m.send({"key": key, "start": start, "sent": d["sent"], "came": at, "left": now()}, addr)
            elif d.get("confirm") == key and key:
                sure, told["by"] = at, addr[0]
                if "place" in d and start - 1 < d["start"] < at + 60:  # not to the last digit: it went through two clocks
                    start, told["place"], told["of"] = d["start"], int(d["place"]), int(d["of"])
                m.send({"confirmed": key}, addr)
        if not sure:
            raise TimeoutError("nobody asked it to dance" if start is None else "the one who asked did not confirm")
        return start, dance, told
    finally:
        m.close()


async def stop(ats) -> None:
    """The one who leads does not go on: the others are told, some of it gets through."""
    m = await _open(None, 0)
    try:
        for _ in range(6):
            for at in ats:
                m.send({"stop": True}, tuple(at))
            await asyncio.sleep(0.05)
    finally:
        m.close()


async def stopped(by: str, port: int = PORT, me="", spot=0.0, troupe=None) -> None:
    """While it dances: comes back when the one who asked it says stop. Whoever else asks is told it is busy."""
    m = await _open(None, port, troupe)
    m.known.add(by)
    try:
        while True:
            _, addr, d = await m.got.get()
            if d.get("stop") and addr[0] == by:
                return
            if "call" in d:
                m.send({"here": d["call"], "name": me, "spot": spot, "troupe": troupe}, addr)
            elif "invite" in d:
                m.send({"key": d.get("key"), "busy": True}, addr)
    finally:
        m.close()
