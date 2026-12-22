"""bench.py out.jsonl <repeats> <at once> <version>...: every request with every version, side by side. Then: bench.py report out.jsonl
A version is a prompt file or - for the brain's own prompt, with @ds behind it for DeepSeek flash:
    SET=b python3 brain/bench/bench.py /tmp/out.jsonl 3 12 - brain/bench/prompt_combined.py -@ds
The code the model writes runs here for real, so on a Mac it is kept from writing under /Users."""
import asyncio, json, os, sys
FENCE = '(version 1)(allow default)(deny file-write* (subpath "/Users"))'
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import one as held
if sys.platform != "darwin":
    sys.exit("bench.py needs macOS (sandbox-exec), to keep the code the model writes from your files")


async def main(out, reps, many, versions, only=""):
    gate = asyncio.Semaphore(many)
    f = open(out, "a")

    async def one(v, i):
        async with gate:
            p = await asyncio.create_subprocess_exec("sandbox-exec", "-p", FENCE, "python3", "-B", "-W", "ignore", HERE + "/one.py", v.split("@")[0] if v[0] == "-" else os.path.abspath(v.split("@")[0]), str(i),
                                                     cwd=held.tempfile.gettempdir(), env=os.environ | {"FAST": v.partition("@")[2]},
                                                     stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, stdin=asyncio.subprocess.DEVNULL)
            try:
                o, _ = await asyncio.wait_for(p.communicate(), 50)
                d = json.loads(o.decode().strip().splitlines()[-1])
            except Exception as e:  # noqa: BLE001
                d = {"group": held.CASES[i][0], "name": held.CASES[i][1], "ok": None, "err": [repr(e)]}
            f.write(json.dumps(d | {"v": v}) + "\n"); f.flush()
    await asyncio.gather(*[one(v, i) for _ in range(reps) for i in range(len(held.CASES)) for v in versions])


def report(path):
    rows = [json.loads(l) for l in open(path)]
    vs = list(dict.fromkeys(r["v"] for r in rows))
    for v in vs:
        for g in dict.fromkeys(r["group"] for r in rows):
            x = [r for r in rows if r["v"] == v and r["group"] == g]
            d = [r for r in x if r["ok"] is not None]
            first = sorted(r["first"] for r in d if r.get("first"))
            print(f"{v:7} {g}: {sum(r['ok'] for r in d)}/{len(d)} right, {sum(r['turns'] for r in d) / len(d):.2f} turns, {sum(r['errors'] > 0 for r in d)} with an error, "
                  f"first words {first[len(first) // 2]:.2f} s" + (f", {len(x) - len(d)} not run" if len(x) != len(d) else ""))
    for g, name in dict.fromkeys((r["group"], r["name"]) for r in rows):
        c = [(sum(bool(r["ok"]) for r in rows if (r["v"], r["name"]) == (v, name)), sum(1 for r in rows if (r["v"], r["name"]) == (v, name))) for v in vs]
        if any(a < b for a, b in c):
            print(f"  {g} {name:18}", "  ".join(f"{v} {a}/{b}" for v, (a, b) in zip(vs, c)))


if __name__ == "__main__":
    if sys.argv[1] == "report":
        report(sys.argv[2])
    else:
        asyncio.run(main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4:]))
