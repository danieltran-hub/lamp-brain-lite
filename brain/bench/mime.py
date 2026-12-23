"""mime.py: what the brain plays in its idle moments. The real brain and model, a pretend body; nothing moves.
Ten lamps, each through one of these little days (what its camera would show, in words). Prints every piece and counts them."""
import asyncio, collections, json, os, re, sys, tempfile, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
TMP = tempfile.mkdtemp(prefix="mime", dir="/tmp")
os.environ |= {"PAI_BUS_ROOT": TMP, "BODY_MOOD_SOCK": f"{TMP}/none.sock"}
import brain as B  # noqa: E402
import motion  # noqa: E402
from llm import load_env  # noqa: E402

DAYS = [
    ("calm, curious", ["a person sits typing on the right", "the person yawns and stretches", "the person holds up a small red ball to the camera", "the ball rolls off the table on the left", "an empty chair"]),
    ("lively, curious", ["a person walks in on the left and waves", "the person sits down", "a cat jumps on the table, close", "the cat looks straight at you", "the cat has gone"]),
    ("low on energy, sleepy", ["a dark room, one person reading", "the same, nothing changed", "the same, nothing changed", "the person closes the book", "the person leaves, the door on the right shuts"]),
    ("calm, content", ["an empty room, sun on the floor on the left", "the same, nothing changed", "a bird sits outside the window on the left", "the bird flies up and away", "the same, nothing changed"]),
    ("lively, content", ["two people laughing together", "one of them dances", "they put a cake with candles on the table", "they blow out the candles", "they hug"]),
    ("calm, curious", ["a person with their head in their hands", "the person wipes their eyes", "the person looks at you", "the person smiles a little", "the person types again"]),
    ("lively, curious", ["a child's face, very close", "the child sticks out its tongue", "the child hides under the table", "the child pops up on the right", "the child runs away"]),
    ("calm, content", ["a person talks on the phone and walks up and down", "the person slams the phone on the table", "the person drinks coffee", "a second lamp, much bigger, is put on the table on the left", "the bigger lamp is switched on"]),
    ("lively, content", ["a person unpacks a cardboard box on the table", "the box is empty now, open towards you", "the person throws the box away", "rain runs down the window", "lightning"]),
    ("low on energy, content", ["a person eats noodles", "steam rises from the bowl", "a noodle falls on the table in front of you", "the person wipes the table", "the same, nothing changed"]),
]


def speed(played) -> float:
    """Degrees a second, all joints together, while it moves."""
    steps = [sum(abs(b - a) for a, b in zip(f, g)) / motion.COUNTS for _, w in played if "move" in w for f, g in zip(w["move"]["frames"], w["move"]["frames"][1:])]
    steps = [x for x in steps if x > 0.5]
    return sum(steps) / len(steps) * 1000 / motion.STEP_MS if steps else 0.0


async def lamp(env, n, mood, scenes):
    b = B.Brain(env | {"BRAIN_STATE": f"{TMP}/s{n}", "IDLE_S": "9999"})
    played, said = [], []

    def act(name, what, **_):
        played.append((name, what))
        return asyncio.ensure_future(asyncio.sleep(0, "over"))

    async def see(*_, **__):
        return "nothing"
    b.robot._act, b.robot.see = act, see
    energy = {"lively": 0.9, "calm": 0.5}.get(mood.split(",")[0], 0.2)
    b.robot.sense = lambda topic, *_: {"mood": mood, "energy": energy, "sleepy": 0.7 if "sleepy" in mood else 0.1} if topic == "life/state" else None
    real_say = b.robot.say
    b.robot.say = lambda text: (said.append(str(text)), real_say(text))[1]
    out = []
    for k, scene in enumerate(scenes):
        played.clear(), said.clear()
        woke = []
        b.emit = b.robot.emit = lambda p, s, t: woke.append(t)
        b.runner = None
        before = len(b.ctx.messages)
        line = b._line("moment", f"a free moment: nothing in particular is going on. You feel {mood}: {b.robot.shows(mood)}. Your camera shows: {scene}", time.time() + 60 * k)
        t0 = time.monotonic()
        await b.take_turn([line], time.monotonic(), {"moment"})
        code = b.runner.code.strip()
        seconds = sum((len(w["move"]["frames"]) - 1) * motion.STEP_MS / 1000 for _, w in played if "move" in w)
        mine = motion.of_mood(mood)[0]
        poses = re.findall(r"""["'](%s)["']""" % "|".join([*motion.POSTURES, *motion.DANCES]), re.sub(r"\"with\": *(\[[^]]*\]|\"\w+\")", "", code))
        out.append({"mood": mood, "fits": sum(p in mine or p == 'recoil' for p in poses), "poses": len(poses), "others": [p for p in poses if p not in mine and p != 'recoil'], "speed": speed(played), "lamp": n, "scene": scene, "code": code, "errors": b.runner.errors + woke, "said": said[:], "moves": len(played),
                    "seconds": round(seconds, 1), "llm": round(time.monotonic() - t0, 2), "kept": len(b.ctx.messages) - before})
    return out


async def main():
    B.log = lambda *a: None
    env = load_env(str(HERE.parent.parent / ".env"))
    got = [x for part in await asyncio.gather(*(lamp(env, n, *d) for n, d in enumerate(DAYS))) for x in part]
    used = collections.Counter(p for x in got for p in [*motion.POSTURES, *motion.DANCES] if re.search(rf"[\"']{p}[\"']", x["code"]))
    for x in got:
        print(f"[{x['lamp']}] {x['scene']}  ({x['seconds']} s)\n    " + x["code"].replace("\n", "\n    ") + (f"\n    !! {x['errors']} {x['said']}" if x["errors"] or x["said"] else ""))
    for mood in dict.fromkeys(x["mood"] for x in got):
        some = [x for x in got if x["mood"] == mood]
        fast = [x["speed"] for x in some if x["speed"]]
        print(f"{mood:24} {sum(x['fits'] for x in some)} of {sum(x['poses'] for x in some)} poses of its mood, {sum(fast) / max(1, len(fast)):.0f} degrees a second, "
              f"others: {dict(collections.Counter(p for x in some for p in x['others']))}")
    codes = [x["code"] for x in got if x["code"] != "pass"]
    print(json.dumps({"moments": len(got), "pass": len(got) - len(codes), "with a posture": sum(any(p in c for p in [*motion.POSTURES, *motion.DANCES]) for c in codes),
                      "different pieces": len(set(codes)), "errors": sum(bool(x["errors"]) for x in got), "spoke": sum(bool(x["said"]) for x in got),
                      "blended": sum('"with"' in c for c in codes), "touched the light": sum("light" in c for c in codes), "gestures": sum("gesture(" in c for c in codes),
                      "seconds, median": sorted(x["seconds"] for x in got)[len(got) // 2], "postures": dict(used)}))
    sys.stdout.flush()
    os._exit(0)

if __name__ == "__main__":
    asyncio.run(main())
