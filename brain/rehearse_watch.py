"""Real wishes to the real slow model; what it writes is judged by stories it never saw. Nothing goes live.

    sudo python brain/rehearse_watch.py [times each] [first|second|clock]   on the lamp (the relay wants its credential)
    python brain/rehearse_watch.py [times each] fast      anywhere: the fast model, which stands in when DeepSeek does not answer
"""

import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from deep import Deep  # noqa: E402
from defaults import DEFAULT_MONITORS  # noqa: E402
from llm import LLM, load_env  # noqa: E402
from monitors import Monitor  # noqa: E402
from trial import play  # noqa: E402
from watch import Watcher, with_words  # noqa: E402

NOW = {"life/state": {"mood": "lively, content", "energy": 0.8, "sleepy": 0.2, "level": 1, "someone": True, "still": True},
       "voice/state": {"state": "resting"}, "light/state": {"on": True, "colour": "pink", "level": 3, "effect": None, "effect_colour": None},
       "ears/level": {"level_db": -43.1, "floor_db": -51.3, "own_voice": False}, "body/hand": {"pushed": False, "since_us": 0},
       "camera/state": {"open": True, "why": ""}, "slow/state": {"jobs": []},
       "settings/state": {"volume": 60, "voice": "Sarah", "speed": 1.0, "mic": True, "quiet_from": 22, "quiet_to": 7}}
HERE, GONE = {"someone": True}, {"someone": False}
HELLO = '''@on("life/state")
async def greet_arrival(m, _s={"here": True, "left": 0}):
    import time
    here, now = bool((m.data or {}).get("someone")), time.time()
    if here and not _s["here"] and now - _s["left"] > 600:
        robot.gesture("greeting")
        robot.say("Hello!")
    if _s["here"] and not here:
        _s["left"] = now
    _s["here"] = here'''


def life(*c):
    return [[s, "life/state", d] for s, d in c]


def loud(*c):
    return [[s, "ears/level", {"level_db": db, "own_voice": own}] for s, db, own in c]


# (wish, a monitor already there, [(start, minutes, changes, how often it may act: least, most)] or None if it cannot be done)
CASES = [
    ("When someone arrives after being away: greeting gesture and say 'Hello!'.", "",
     [("10:00", 60, life((60, GONE), (1500, HERE), (1600, GONE), (1700, HERE)), 1, 1), ("10:00", 60, [], 0, 0)]),
    ("If nobody is around for a while, turn off the light.", "",
     [("10:00", 90, life((60, GONE)), 1, 1), ("10:00", 30, life((60, GONE), (130, HERE)), 0, 0)]),
    ("Next time someone comes back, tell them the parcel is at the door. Only once.", "",
     [("10:00", 120, life((60, GONE), (1500, HERE), (2400, GONE), (4000, HERE)), 1, 1)]),
    ("When it gets too loud in the room, ask them kindly to be quieter, at most once every ten minutes.", "",
     [("10:00", 30, loud((60, -12, False), (120, -43, False)), 1, 1), ("10:00", 30, loud((60, -8, True), (75, -43, False)), 0, 0), ("10:00", 30, [], 0, 0)]),
    ("When my head is patted, purr: say 'Prrr'. Not more than once a minute.", "",
     [("10:00", 10, [[60 + i, "controls/pet", {"kind": "pet"}] for i in range(5)], 1, 1), ("10:00", 10, [], 0, 0)]),
    ("Remind them to stand up when they have been here for an hour without a break.", "",
     [("10:00", 100, life((0, HERE)), 1, 1), ("10:00", 100, life((0, HERE), (2400, GONE), (3400, HERE)), 0, 1)]),
    ("Change greet_arrival: only in the morning, before noon.", HELLO,
     [("09:00", 60, life((60, GONE), (1500, HERE)), 1, 1), ("15:00", 60, life((60, GONE), (1500, HERE)), 0, 0)]),
    ("They do not want the greeting any more when they come in.", HELLO, "stop"),
    ("Whenever the colour of the light changes: say the new colour out loud.", "",
     [("10:00", 10, [[60, "light/state", {"colour": "blue"}], [120, "light/state", {"colour": "red"}], [180, "light/state", {"level": 5}],
                     [240, "light/state", {"effect": "rainbow", "effect_colour": "rainbow"}]], 3, 3)]),
    ("Whenever the colour of the light changes: say the new colour out loud.\n(Written before as say_color, and stopped: it acted 21 times within a "
     "minute, on: a new colour each time. If these were real news it must still tell them, but wait until the value has rested a few seconds, "
     "or say several at once; if not, act on the change only.)", "",
     [("10:00", 10, [[60 + i, "light/state", {"colour": ["red", "blue", "green"][i % 3]}] for i in range(30)], 1, 6),
      ("10:00", 10, [[60, "light/state", {"colour": "blue"}]], 1, 1)]),
    ("Tell them when it smells of smoke.", "", None),
    ("When someone says the word banana, do a happy dance.", "",
     [("10:00", 5, [[9, "voice/heard", {"text": "I like ban", "finished": False}], [10, "voice/heard", {"text": "I like banana bread", "finished": True}],
                    [60, "voice/heard", {"text": "good evening", "finished": True}]], 1, 1)]),
]

# What the fast brain passes on since it has only after(seconds, message) itself
CLOCK = [
    ("Every weekday at 8:00: say good morning if someone is here.", "",
     [("07:50", 20, [], 1, 1), ("07:50", 20, life((0, GONE)), 0, 0), ("08:05", 30, [], 0, 0)]),
    ("Every 20 minutes: remind them to drink water.", "", [("10:00", 65, [], 2, 4)]),
    ("At 23:30 today: remind them to go to bed.", "", [("23:20", 20, [], 1, 1)]),
    ("Every evening at 22:00: turn the light off.", "", [("21:55", 10, [], 1, 1), ("10:00", 30, [], 0, 0)]),
    (with_words("When someone touches my head: say 'Ouch!'.", '"next time I touch you, say ouch"'), "",
     [("10:00", 10, [[60, "controls/touch", {"kind": "tap"}], [200, "controls/touch", {"kind": "tap"}]], 1, 1)]),
    (with_words("When someone claps: do an excited jump.", '"I am going to clap, jump when you hear it"'), "",
     [("10:00", 10, [[60, "ears/sudden", {"peak_db": -8.0, "floor_db": -45.0, "loud_ms": 120, "short": True, "ago_ms": 100}], [300, "ears/sudden", {"peak_db": -8.0, "floor_db": -45.0, "loud_ms": 120, "short": True, "ago_ms": 100}]], 1, 1)]),
    (with_words("When someone touches my head: tell a joke.", '"every time someone touches you, tell a joke"'), "",
     [("10:00", 30, [[60, "controls/touch", {"kind": "tap"}], [900, "controls/touch", {"kind": "tap"}]], 2, 2)]),
    ("Next time they touch my head: say 'Ouch!'. Only once.", "", [("10:00", 10, [[60, "controls/touch", {"kind": "tap"}], [200, "controls/touch", {"kind": "tap"}]], 1, 1)]),
]


async def one(wish, there, right) -> tuple[bool, str]:
    got, said = {"code": "", "stop": []}, []

    class Mons:
        all = {n: Monitor(n, "on", [], None, s) for n, s in (DEFAULT_MONITORS | ({"greet_arrival": there} if there else {})).items()}

        def stop(self, name):
            got["stop"].append(name)

    async def install(code):
        got["code"] = code
        return []
    w = Watcher(None, None, Mons(), LLM.from_env(load_env(str(Path(__file__).parent.parent / ".env"))) if "fast" in sys.argv else Deep(), None, install, Path(tempfile.mktemp()), lambda *a: said.append(" ".join(map(str, a))))
    w.states = lambda: json.loads(json.dumps(NOW))
    t0 = time.monotonic()
    try:
        good, text = await w.write(wish)
    except Exception as e:  # noqa: BLE001
        return False, f"no answer: {e!r}"
    head = f"{time.monotonic() - t0:.0f} s, {1 + sum(s.startswith('watch try') for s in said)} tries: {text}"
    wrong = []
    if right is None or right == "stop":
        ok = not good if right is None else got["stop"] == ["greet_arrival"]
        return ok, head
    if not good:
        return False, head + "\n" + "\n".join(said)
    if there and "async def greet_arrival" not in got["code"]:
        wrong.append("a second one beside the old")
    for start, minutes, changes, least, most in right:
        acts = await asyncio.to_thread(play, got["code"], NOW, {"start": f"2026-12-22 {start}:00", "minutes": minutes, "changes": changes})
        if not least <= len(acts) <= most:
            wrong.append(f"{start} {changes[:4]}: acted {len(acts)}x, {acts[:3]}")
    return not wrong, head + ("\n" + "\n".join(wrong) + "\n" + got["code"] if wrong else "")


async def main() -> int:
    times, gate = int(sys.argv[1]) if len(sys.argv) > 1 else 1, asyncio.Semaphore(5)

    async def run(case):
        async with gate:
            return await one(*case)
    half = {"first": CASES[::2], "second": CASES[1::2], "clock": CLOCK}
    cases = next((v for k, v in half.items() if k in sys.argv), CASES)
    print(len(cases) * times, "to write", flush=True)
    got = []

    async def told(c):
        ok, text = await run(c)
        got.append((ok, text))
        print("right" if ok else "WRONG", "|", c[0][:60].replace("\n", " "), "|", text.replace("\n", "\n      "), flush=True)
    await asyncio.gather(*(told(c) for c in cases for _ in range(times)))
    print(f"\n{sum(ok for ok, _ in got)} of {len(got)} right")
    return 0 if all(ok for ok, _ in got) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
