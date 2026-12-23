"""Once a night the body starts afresh. It keeps every move it was ever sent in memory and refuses new ones when that is full
(moves.rs: 4 MiB of replaced moves, some 1600 of the longest), which a lively lamp reaches in a day or two. It lowers the arm and
stands up again by itself, so only in the quiet hours, with nobody there and nothing going on."""

from __future__ import annotations

import asyncio
import time

import settings

BODY = "lite-body"
OLD_S = 20 * 3600  # so once a night, also when last night's came late
LOOK_S = 300


def due(age_s: float | None, hour: int, conf: dict, life: dict | None, idle: bool) -> bool:
    """`life` is a fresh life/state: without one nobody knows whether someone is there."""
    night = settings.is_quiet(hour, conf) or hour in (3, 4)  # for who has no quiet hours
    return bool(night and idle and age_s is not None and age_s > OLD_S and life and life.get("someone") is False)


async def _systemctl(*args: str) -> tuple[int, str]:
    p = await asyncio.create_subprocess_exec("systemctl", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    out, _ = await asyncio.wait_for(p.communicate(), 10)
    return p.returncode or 0, out.decode().strip()


async def body_age() -> float | None:
    """Seconds since the body started; None where it does not run (a simulated lamp)."""
    try:
        code, out = await _systemctl("show", BODY, "-p", "ActiveEnterTimestampMonotonic", "--value")
    except (OSError, asyncio.TimeoutError):
        return None
    return time.monotonic() - int(out) / 1e6 if code == 0 and out.isdigit() and int(out) else None


async def restart_body() -> bool:
    return (await _systemctl("restart", "--no-block", BODY))[0] == 0


class Nightly:
    def __init__(self, robot):
        self.robot, self.next = robot, time.monotonic() + LOOK_S

    async def look(self, idle: bool) -> bool:
        """Called every few seconds; True when the body was sent to start again."""
        if time.monotonic() < self.next:
            return False
        self.next = time.monotonic() + LOOK_S
        idle = idle and not (self.robot.body and not self.robot.body.done())
        if not due(await body_age(), time.localtime().tm_hour, settings.current(self.robot.bus), self.robot.sense("life/state", 10), idle):
            return False
        return await restart_body()
