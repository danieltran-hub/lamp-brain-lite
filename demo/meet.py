"""How two lamps start at the same moment. One invites; the other answers when it will be ready to start, by its own clock, and what its clock
says now; the first works out how the clocks differ (from the quickest of many answers: slow Wi-Fi is what makes the error) and confirms. Then
each starts by its own clock, and nothing has to arrive in time any more. Only the partner's address is listened to."""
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
    def __init__(self, partner: str):
        self.partner, self.got = partner, asyncio.Queue()

    def datagram_received(self, data, addr):
        at = now()
        try:
            if addr[0] == self.partner:
                self.got.put_nowait((at, addr, json.loads(data)))
        except ValueError:
            pass


async def _open(partner: str, port: int):
    ip = (await asyncio.get_running_loop().getaddrinfo(partner, None, family=socket.AF_INET))[0][4][0]
    transport, m = await asyncio.get_running_loop().create_datagram_endpoint(lambda: Meeting(ip), local_addr=("0.0.0.0", port))
    m.send = lambda what, addr=None: transport.sendto(json.dumps(what).encode(), addr or (ip, PORT))
    m.close = transport.close
    return m


async def _next(m, seconds: float):
    try:
        return await asyncio.wait_for(m.got.get(), max(0.001, seconds))
    except asyncio.TimeoutError:
        return None


async def invite(partner: str, dance: str, patience: float = 30, port: int = 0) -> tuple[float, dict]:
    """The start, by this lamp's clock. Raises TimeoutError if the partner does not answer, or not in time to be sure."""
    m, key, best, answers = await _open(partner, port), secrets.token_hex(4), None, 0
    try:
        end, n = now() + patience, 0
        while answers < 40 and now() < end:
            n += 1
            m.send({"invite": dance, "key": key, "n": n, "sent": now()})
            wait = now() + (0.04 if answers else 0.4)
            while got := await _next(m, wait - now()):
                at, _, d = got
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
        start = best[2] - best[1]
        while now() < start - 0.5:  # until it says it knows
            m.send({"confirm": key})
            got = await _next(m, 0.1)
            if got and got[2].get("confirmed") == key:
                return start, {"answers": answers, "quickest_ms": round(best[0] * 1000, 1), "clocks_differ_s": best[1]}
        raise TimeoutError(f"{partner} did not hear the confirmation")
    finally:
        m.close()


async def answer(partner: str, ready_in: float = 6.0, patience: float = 60, port: int = PORT) -> tuple[float, str]:
    """Waits to be invited; the start, by this lamp's clock, and the dance. Raises TimeoutError if nobody asks, or does not confirm."""
    m, key, start, dance, sure = await _open(partner, port), None, None, "", 0.0
    try:
        end = now() + patience
        while now() < (end if start is None else start - 0.3):
            if sure and now() > sure + 0.6:  # it has heard that we know
                break
            got = await _next(m, 0.2)
            if not got:
                continue
            at, addr, d = got
            if "invite" in d:
                if d["key"] != key and not sure:
                    key, dance, start = d["key"], d["invite"], at + ready_in  # said once, and kept to
                if d["key"] == key:
                    m.send({"key": key, "start": start, "sent": d["sent"], "came": at, "left": now()}, addr)
            elif d.get("confirm") == key and key:
                sure = at
                m.send({"confirmed": key}, addr)
        if not sure:
            raise TimeoutError("nobody asked it to dance" if start is None else f"{partner} did not confirm")
        return start, dance
    finally:
        m.close()
