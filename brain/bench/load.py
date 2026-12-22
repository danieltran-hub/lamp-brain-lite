"""load.py [users...]: how long the first words take when so many ask at the same moment, qwen4 and DeepSeek flash (through the relay,
which real lamps use too: keep it short)."""
import asyncio, os, random, re, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)) + "/"
sys.path[:0] = [HERE + "..", HERE]
from llm import LLM, load_env
import fastds
import one as held
from prompt import PERSONA_AND_API as P
ENV = load_env(HERE + "../../.env")
ns = {}
exec(open(HERE + "talk.txt").read().split("CASES =")[0], ns)
TALK = ns["_talk"].splitlines()
QS = [c[2].split(" // ")[0].lstrip("-") for c in held.CASES] + TALK
SAY = re.compile(r"""say\(\s*f?["'][^"'{]{3,}""")


def talk(u, rnd):
    m = []
    for i in range(4):
        m += [{"role": "user", "content": f'[Tue 22 Dec 2{i}:1{u % 10}:0{i} heard] "{rnd.choice(TALK)}" (to you)'},
              {"role": "assistant", "content": f'robot.gesture("nod")\nawait robot.say("I hear you, friend number {u}.")'}]
    return m


def q(x, p):
    x = sorted(x)
    return x[min(len(x) - 1, int(len(x) * p))] if x else float("nan")


async def user(u, make, rounds, gate, out):
    rnd = random.Random(u)
    c, m = make(), talk(u, rnd)
    try:  # connection open and own conversation cached, as in the middle of a talk
        await asyncio.wait_for(c.warm(P, m), 40)
        ready = True
    except Exception as e:  # noqa: BLE001
        out.append({"err": "start " + repr(e)[:140]})
        ready = False
    gate["n"] -= 1
    if gate["n"] <= 0:
        gate["go"].set()
    await gate["go"].wait()
    for _ in range(rounds if ready else 0):
        m2 = m + [{"role": "user", "content": f'[Tue 22 Dec 23:14:09 heard] "{rnd.choice(QS)}" (to you)'}]
        t, r = time.monotonic(), {"first": None, "say": None}

        async def go():
            s = ""
            async for x in c.stream(P, m2, max_tokens=400, stop=["\n```"]):
                r["first"] = r["first"] or time.monotonic() - t
                s += x
                if r["say"] is None and SAY.search(s):
                    r["say"] = time.monotonic() - t
        try:
            await asyncio.wait_for(go(), 45)
            out.append(r | {"all": time.monotonic() - t})
        except Exception as e:  # noqa: BLE001
            out.append({"err": repr(e)[:180]})


async def main():
    alive = {"qwen4": lambda: LLM.from_env(ENV), "deepseek": fastds.DS}
    for n in map(int, sys.argv[1:] or (1, 10, 25, 50)):
        for name in list(alive):
            out, gate = [], {"n": n, "go": asyncio.Event()}
            r = 8 if n == 1 else 4 if n == 10 else 3
            t = time.monotonic()
            await asyncio.gather(*[user(u, alive[name], r, gate, out) for u in range(n)])
            bad = [o["err"] for o in out if "err" in o]
            ok = [o for o in out if o.get("first")]
            f, say, al = ([o[k] for o in ok if o[k]] for k in ("first", "say", "all"))
            print(f"{n:3} {name:8} ok {len(ok)}/{len(out)} | first token {q(f, .5):.2f} / {q(f, .9):.2f} | first words {q(say, .5):.2f} / {q(say, .9):.2f} / max {max(say or [0]):.2f}"
                  f" | whole reply {q(al, .5):.2f} / {q(al, .9):.2f} | {time.monotonic() - t:.0f} s", *(["| " + bad[0]] if bad else []), flush=True)
            if len(bad) > .2 * len(out):
                alive.pop(name)
                print("    not raising further:", name, flush=True)
            await asyncio.sleep(1)
asyncio.run(main())
