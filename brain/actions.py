"""What a lamp may be invited to do: an action by its name, or a set of them that begin together. It is data, never code: a lamp does nothing for another
that is not in this file.

  "dance_529"                                                    a show: alone, for it takes the speaker
  {"light": "red", "gesture": "happy", "say": "Merry Christmas!"}    a set: all at the moment agreed
  [{"light": "red"}, {"after": 2, "say": "Boo!"}]                 the same, some of it so many seconds later"""

from __future__ import annotations

import json
import re
import time

import motion
from robot import COLOURS, GESTURES, NEAR

VERSION = "basic 2"  # of the basic ones
SHOWS = {"dance_529": "private/529.wav", "dance_duet": "private/battle.wav"}  # and their songs
BASIC = ("say", "light", "gesture", "dance", "move")
MOST, MOST_CHARS, MOST_S = 12, 700, 60


def check(actions) -> list[dict]:
    """As a list of dicts, if every lamp can do them; or a ValueError that says what is wrong."""
    actions = {actions: True} if isinstance(actions, str) else actions
    actions = [actions] if isinstance(actions, dict) else actions
    if not isinstance(actions, list) or not 0 < len(actions) <= MOST or not all(isinstance(a, dict) for a in actions):
        raise ValueError(f"actions are the name of a show ({', '.join(SHOWS)}), a dict like {{'light': 'red', 'say': 'Hello!'}}, or a list of 1 to {MOST} of those")
    for a in actions:
        names = set(a) - {"after"}
        if not names or (odd := names - {*BASIC, *SHOWS}):
            raise ValueError(f"no action {', '.join(sorted(map(str, odd))) if names else 'named'}; have: {', '.join([*BASIC, *SHOWS])}")
        if names & set(SHOWS) and (len(names) > 1 or len(actions) > 1):
            raise ValueError(f"{', '.join(names & set(SHOWS))} is done alone, with no other action")
        if type(a.get("after", 0)) not in (int, float) or not 0 <= a.get("after", 0) <= MOST_S:
            raise ValueError(f"after is 0 to {MOST_S} seconds")
        if "say" in a and not (isinstance(a["say"], str) and 0 < len(a["say"]) <= 200):
            raise ValueError("say is a text of 1 to 200 characters")
        for name, have in (("light", COLOURS + ["rainbow"]), ("gesture", [*GESTURES, *NEAR, *motion.DANCES]),
                           ("dance", [g[6:] for g in GESTURES if g.startswith("dance_")] + list(motion.DANCES))):
            if name in a and a[name] not in have:
                raise ValueError(f"no {name} {a[name]!r}; have: {', '.join(have)}")
        if "move" in a:
            try:
                motion.parts(a["move"] if isinstance(a["move"], list) else [a["move"]], 0.3, 1.0)
            except Exception as e:  # noqa: BLE001
                raise ValueError(f"move: {e}") from None
    if len(json.dumps(actions)) > MOST_CHARS:
        raise ValueError(f"too long to send: {len(json.dumps(actions))} characters, {MOST_CHARS} at most")
    return actions


def show(actions: list) -> str:
    """The name of the show, or empty."""
    return next((n for n in actions[0] if n in SHOWS), "")


def moves(actions: list) -> bool:
    return any(set(a) & {"gesture", "dance", "move", *SHOWS} for a in actions)


def only_moves(actions: list) -> bool:
    return not any(set(a) & {"say", "light"} for a in actions)


def ready(actions: list) -> float:
    """Seconds a lamp needs before the moment: 7 to get up from the folded rest, 3.4 more to take their places in a show; the words are fetched ahead."""
    return 15.0 if show(actions) else 8.0 if moves(actions) else 4.0 if any("say" in a for a in actions) else 0.5


def length(actions: list) -> float:
    return 40.0 if show(actions) else max(float(a.get("after", 0)) for a in actions) + 12


def words(actions: list) -> set[str]:
    return set(re.findall(r"[^\W_]+(?:'\w+)?", " ".join(a.get("say", "") for a in actions).lower()))


def moment(at, now: float | None = None) -> float | None:
    """at: "15:00", "15:00:30", "3 pm", or seconds from now; None: as soon as they can. As time.time() tells it."""
    now = time.time() if now is None else now
    if at is None or at == "":
        return None
    if type(at) in (int, float):
        when = now + at
    else:
        m = re.fullmatch(r"\s*(\d{1,2})(?::(\d\d))?(?::(\d\d))?\s*([ap])?\.?m?\.?\s*", str(at).lower())
        if not m or not (m[2] or m[4]) or int(m[1]) > 23 or int(m[2] or 0) > 59 or int(m[3] or 0) > 59:
            raise ValueError(f"at is a time like '15:00' or '15:00:30', or seconds from now, not {at!r}")
        hour = int(m[1]) % 12 + 12 * (m[4] == "p") if m[4] else int(m[1])
        day = time.localtime(now)
        when = time.mktime((day.tm_year, day.tm_mon, day.tm_mday, hour, int(m[2] or 0), int(m[3] or 0), 0, 0, -1))
        if when <= now:  # tomorrow
            when = time.mktime((day.tm_year, day.tm_mon, day.tm_mday + 1, hour, int(m[2] or 0), int(m[3] or 0), 0, 0, -1))
    if not 0 < when - now <= 24 * 3600:
        raise ValueError("at is within the next 24 hours")
    return when
