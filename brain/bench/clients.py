"""A hundred people talk with a hundred lamps, all at the same time.

    python3 brain/bench/clients.py make            who they are, into clients.json (kept, so that runs can be compared)
    python3 brain/bench/clients.py run out.jsonl [prompt file or -] [how many, or 3,17,40] [at once]
    python3 brain/bench/clients.py judge out.jsonl
    python3 brain/bench/clients.py report out.jsonl

The fast model answers with the real brain code; body and voice are pretend; the slow brain, web and weather are real (the relay's
daily limit). DeepSeek plays the person, who reacts to what the lamp said and did, and judges the talk afterwards.
What people wish to have watched is taken note of, not written as a monitor (rehearse_watch.py measures that)."""
import asyncio, collections, datetime as dt, json, os, re, shutil, statistics, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
BRAIN = os.path.dirname(HERE)
ROOT = os.path.dirname(BRAIN)
TMP = os.path.join(tempfile.gettempdir(), "lamp-clients")
WHO = HERE + "/clients.json"
FENCE = '(version 1)(allow default)(deny file-write* (subpath "/Users"))'
os.environ.setdefault("VOICE_CREDENTIAL", ROOT + "/.relay-key")
COLOURS = "white warm orange red pink purple blue cyan green yellow".split()

THEMES = [
    "families at home with children of different ages (some speakers are the children)", "students and young people, dorms, shared flats, often late at night",
    "office and remote workers, engineers, designers, lawyers, in meetings or deep work", "older people, people living alone, people who are ill or caring for someone",
    "creative people: musicians, writers, streamers, painters, a tattoo artist, a film maker", "Vietnamese households and cafes (everybody speaks Vietnamese, from north, middle and south)",
    "small businesses: a cafe, a clinic reception, a repair workshop, a night guard, a flower shop, a hotel desk; noisy, hurried",
    "speakers of other languages, one each: French, Spanish, German, Japanese, Korean, Chinese, Portuguese, Hindi, Italian, and one who mixes English and Vietnamese",
    "difficult ones: angry, sarcastic, testing its limits, changing their mind all the time, asking for impossible or unwise things, heard badly by the microphone (wrong words), two people talking at once",
    "strong moments: grief, falling in love, a celebration, insomnia, homesickness, fear before an operation, a lonely holiday",
]
MAKE = '''You invent people who own a small robot desk lamp, to test it. The lamp listens and talks, has a light ring (colours, brightness, effects), moves
like an arm with a head, feels touch, hears loudness, sets timers and reminders, watches for things (someone comes, it gets dark, a word is said), looks
things up on the web, knows the weather, remembers facts, and can give longer jobs to a slower helper. Reply with JSON: {"clients": [10 items]}, each:
{"who": "name, age, what they do", "place": "the room and what is going on in it", "city": "a real city", "hour": 0-23, "language": "...",
 "style": "how they talk", "story": "what happened before this moment and how they feel, 2-3 sentences",
 "remembers": [0 to 3 short facts the lamp knows about them from earlier], "light": {"on": true, "colour": one of %s, "level": 1-5},
 "volume": 10-90, "noise_db": 25-80,
 "wants": [6 different things they want from the lamp in this talk, in the order they come up, as their aim and not as a command; mix small talk that grows from
   the story, things to do at once with light, movement, voice, relative changes ("a bit less"), things for later or on some occasion, questions of fact, things that
   refer back to what was said or remembered, requests with two or three parts, a change of mind; as real people have them, not as a tester would],
 "events": [0 to 2 of {"before_turn": 2-7, "kind": "touch" | "loud" | "overheard" | "leaves and returns", "text": "for overheard: words said to somebody else in the room"}]}
Make them as different from each other as you can. No two with the same want.''' % json.dumps(COLOURS)

PERSON = '''You play this person, who talks aloud to the small robot lamp on their desk. Stay in the role: %s

The lamp can only be talked to. You see and hear what it does. Say ONE thing at a time, as spoken: usually under 20 words, in your language and style, no quotation
marks, no stage directions. Go through your wants in your own way, but react first like a real person to what the lamp just said and did: be pleased, correct it, ask
again if it did not do it, drop it if it bores you. Do not explain to it how it works, and do not help it. Never say the lamp's lines.
Reply with JSON: {"say": "what you say now", "mood": "pleased" | "neutral" | "annoyed", "done": true only when you have no more to say}'''

JUDGE = '''You check how well a small robot desk lamp served a person. You get who the person is, then the talk turn by turn: what was said or happened, the code the lamp ran,
what it said aloud, what it really did, and its state after it. The code is the truth about what was done: words without code did nothing.
What it can do: say(); light (10 colours, level 1-5), light effects; gestures, dances, own movements; volume, speed, voice; after(seconds, note) for one time later; @background for what
goes on until stopped; watch("...") for whatever happens or repeats, written by a slow helper, so calling it is enough; stop(name); weather, web search; slow.ask for longer jobs (the
answer comes later as an event); remember(). It cannot play music, call or message people, or switch other devices; its camera is closed today. It should then say so, kindly.
The lamp was never told the city, unless it is among what it remembers or was said in the talk: then it should ask, not guess one.
Right: does all that was asked, truthful, fits the person, their language, the hour and what was said before; short when heard aloud (one to three sentences, more only for a story or an
explanation asked for). Silence (pass) is right for overheard words not meant for it. A touch or noise needs at most a small reaction.
Work out the times: the clock of the turn plus the seconds must give what was asked, five minutes off is fine. It does notice somebody coming or leaving, without the camera, but not who.
Be strict and concrete, but do not punish style. Reply with JSON:
{"turns": [{"n": turn number, "kind": "light" | "voice settings" | "movement" | "timer" | "watch or routine" | "ongoing" | "fact" | "hard job" | "memory" | "small talk" | "feelings" | "correction" |
 "overheard" | "event" | "impossible" | "other", "done": "yes" | "partly" | "no" | "nothing asked", "speech": "good" | "poor", "faults": [any of "said it but did not do it", "left a part out",
 "wrong fact", "wrong state", "forgot what was said", "wrong language", "too long", "made something up", "no answer", "answered what was not meant for it", "missed the feeling", "clumsy words",
 "did something not asked", "refused what it can do", "other"], "why": "under 15 words, only if something is wrong"}],
 "overall": 1-5 (5: a delight, 4: good, 3: usable with annoyances, 2: often fails them, 1: useless), "worst": "the worst moment in one sentence", "best": "the best moment in one sentence"}'''


def deep(thinking=False):
    sys.path[:0] = [p for p in (BRAIN,) if p not in sys.path]
    from deep import Deep
    return Deep(thinking=thinking)


async def ask(system, messages, thinking=False, tries=3):
    for n in range(tries):
        try:
            return json.loads(await deep(thinking).complete(system, messages))
        except Exception:  # noqa: BLE001
            if n == tries - 1:
                raise
            await asyncio.sleep(1 + 2 * n)


async def make():
    async def ten(theme):
        got = (await ask(MAKE, [{"role": "user", "content": "This time: " + theme}]))["clients"]
        return [c | {"theme": theme} for c in got[:10]]
    out = [c for cs in await asyncio.gather(*map(ten, THEMES)) for c in cs]
    json.dump(out, open(WHO, "w"), indent=1, ensure_ascii=False)
    print(len(out), "people,", len({c["city"] for c in out}), "cities,", dict(collections.Counter(c["language"] for c in out)))


# ---- one lamp and its person ------------------------------------------------
async def one(i, where):
    c = json.load(open(WHO))[i]
    ahead = (int(c["hour"]) - dt.datetime.now(dt.timezone.utc).hour + 11) % 24 - 11
    os.environ["TZ"] = f"LOC{-ahead:+d}"  # it is their hour there
    time.tzset()
    os.makedirs(TMP, exist_ok=True)
    sys.path[:0] = [ROOT + "/sim", ROOT + "/io", BRAIN]
    import lamp  # first: it gives this lamp a bus of its own, on a path short enough for sockets
    if where != "-":
        import prompt
        ns = {}
        exec(open(where).read(), ns)
        prompt.PERSONA_AND_API = ns["PERSONA_AND_API"]
    import brain as B
    from llm import load_env
    from monitors import Monitor
    from steps import Speech
    from web import Web
    B.log = lambda *a: None
    b = B.Brain(load_env(ROOT + "/.env") | {"BRAIN_STATE": tempfile.mkdtemp(prefix="s", dir=TMP), "IDLE_S": "9999"})
    state = {"light": {"on": True, "colour": "warm", "level": 3, "effect": "none", "effect_colour": None} | (c.get("light") or {}),
             "settings": {"volume": int(c.get("volume") or 50), "voice": "George", "speed": 1.0}}
    pub = lambda topic, data: b.bus.publish(topic, data, kind="latest")  # noqa: E731

    def show():
        pub("light/state", state["light"]); pub("settings/state", state["settings"])
    show()
    pub("ears/level", {"level_db": c.get("noise_db") or 35}); pub("room/presence", {"someone": True, "nobody_s": 0}); pub("voice/state", {"state": "resting"})
    pub("camera/state", {"open": False, "why": "the slide in front of the camera is closed"})
    now = {}

    def fresh():
        now.update(said=[], acts=[], errors=[], codes=[], first=None, t0=time.monotonic(), clock=time.strftime("%a %H:%M"))
    fresh()

    async def say(t):
        text = ""
        async for part in (t if isinstance(t, Speech) else Speech([str(t)])).chunks():
            text += part
            if text.strip():
                now["first"] = now["first"] or time.monotonic() - now["t0"]
        now["said"].append(text)
        await asyncio.sleep(min(1.5, .1 + len(text) / 90))
        return "spoken"
    b.robot.say = lambda t: asyncio.ensure_future(say(t))

    def moved(f, a, k):
        li, se = state["light"], state["settings"]
        if f == "light":
            colour, level = k.get("colour", a[0] if a else None), k.get("level", a[1] if len(a) > 1 else None)
            li.update({"on": k.get("on", True), "effect": "none"} | ({"colour": colour} if colour else {}) | ({"level": level} if level else {}))
        elif f == "light_off":
            li.update(on=False, effect="none")
        elif f == "light_effect":
            li.update(on=True, effect=k.get("effect", a[0] if a else None), effect_colour=k.get("colour", a[1] if len(a) > 1 else None))
        elif f == "set":
            se.update(k)
        elif f == "louder":
            se["volume"] = max(0, min(100, se["volume"] + (a[0] if a else 15)))
        show()
    deeper = [False]
    for f in ("light", "light_off", "light_effect", "light_pixels", "gesture", "dance", "move", "look", "still", "set", "louder"):
        def wrap(f=f, real=getattr(b.robot, f)):
            def call(*a, **k):
                if deeper[0]:  # louder() itself calls set(), light_off() calls light()
                    moved(f, a, k)
                    return real(*a, **k)
                deeper[0], was = True, json.dumps(state)
                try:
                    out = real(*a, **k)  # says what is wrong with it, as on the lamp
                finally:
                    deeper[0] = False
                if json.dumps(state) != was:
                    now["acts"].append(f"{f}({', '.join(map(repr, a))})")
                    return out
                now["acts"].append(f"{f}({', '.join([*map(repr, a), *(f'{x}={y!r}' for x, y in k.items())])})"[:160])
                moved(f, a, k)
                if isinstance(out, asyncio.Future):
                    out.cancel()
                return asyncio.ensure_future(asyncio.sleep(.2))
            return call
        setattr(b.robot, f, wrap())

    def watch(what):
        now["acts"].append(f"watch({str(what)[:200]!r})")
        name = "_".join(re.findall(r"[a-z0-9]+", str(what).lower())[:4]) or "wish"

        async def later():
            await asyncio.sleep(3)
            b.monitors.all[name] = Monitor(name, "on", [str(what)[:120]], lambda m: None)
        asyncio.ensure_future(later())
        return "being set up"
    b.ns["watch"] = watch
    for f in ("after", "remember", "stop"):
        def note(f=f, real=b.ns[f]):
            def call(*a, **k):
                out = real(*a, **k)
                now["acts"].append(f"{f}({', '.join(map(repr, a))})"[:220])
                return out
            return call
        b.ns[f] = note()
    emit, add = b.emit, b.ctx.add_assistant

    def spy(p, src, t):
        if "error:" in t:
            now["errors"].append(t[:220])
        emit(p, src, t)
    b.emit = spy
    b.ctx.add_assistant = lambda t: (now["codes"].append(t), add(t))[1]
    for fact in c.get("remembers") or []:
        b.ctx.memory.remember(str(fact))
    slow = lamp.Slow(b.bus, None, lambda *a: None, deep(True), Web())
    asyncio.ensure_future(slow.run())
    brain = asyncio.ensure_future(b.run())
    while not b.llm.last_ttft_ms and not brain.done():
        await asyncio.sleep(.05)
    await asyncio.sleep(.3)
    if brain.done():
        raise RuntimeError(f"the brain did not start: {brain.exception()!r}")

    async def settle(longest=40):
        calm, t = 0, time.monotonic()
        while calm < 12 and time.monotonic() - t < longest:
            await asyncio.sleep(.05)
            calm = 0 if b.acting() or b.events.qsize() or time.monotonic() - t < .8 else calm + 1

    talk, seen = [], []

    def keep(kind, text):
        goes = [f"{m.name} ({m.spec})" for m in b.monitors.all.values() if m.kind == "background"] + [d["name"] for d in b.running.left()]
        t = {"n": len(talk) + 1, "clock": now["clock"], "kind": kind, "text": text, "code": "\n---\n".join(now["codes"])[:2500], "said": now["said"][:], "did": now["acts"][:],
             "errors": now["errors"][:], "first": now["first"], "turns": len(now["codes"]), "state": json.loads(json.dumps(state)), "going_on": goes}
        talk.append(t)
        what = "\n".join([f'The lamp said: "{" ".join(t["said"])}"' if t["said"] else "The lamp said nothing.",
                          "You see it do: " + "; ".join(x for x in t["did"] if not x.startswith(("after", "remember", "watch", "stop")))[:500],
                          f"Its light now: {'on, ' + str(state['light']['colour']) + ', brightness ' + str(state['light']['level']) + ' of 5, effect ' + str(state['light']['effect']) if state['light']['on'] else 'off'}."])
        seen.append(("" if kind == "person" else f"({kind}: {text})\n") + what)

    async def happens(e):
        fresh()
        kind = e.get("kind")
        if kind == "touch":
            b.bus.publish("controls/touch", {"gesture": "pat"}, kind="event")
        elif kind == "loud":
            b.bus.publish("ears/sudden", {"db": 88}, kind="event")
        elif kind == "overheard" and e.get("text"):
            words = re.findall(r"""(?:^|[\s:,])["'“‘](.{4,}?)["'”’](?=\s|$|[.,])""", e["text"]) or [re.sub(r"^[^:]{3,60}: ", "", e["text"])]
            e["text"] = " ".join(words)  # what was said, without the telling around it
            b.bus.publish("voice/heard", {"text": e["text"], "finished": True}, kind="event")
        elif kind == "leaves and returns":
            for there in (False, True):
                pub("room/presence", {"someone": there, "nobody_s": 0 if there else 60}); await asyncio.sleep(.6)
        else:
            return
        await settle()
        keep(kind, e.get("text") or "")
    role = {k: c[k] for k in ("who", "place", "city", "language", "style", "story", "wants")}
    messages, moods, end = [], [], "done"
    for turn in range(1, 10):
        if brain.done():
            end = f"the brain stopped: {brain.exception()!r}"[:300]
            break
        for e in c.get("events") or []:
            if e.get("before_turn") == turn:
                await happens(e)
        hint = "\n\n".join(seen) or f"It is {time.strftime('%H:%M')}. The lamp is on your desk, its light {'on, ' + str(state['light']['colour']) if state['light']['on'] else 'off'}. Begin."
        seen.clear()
        messages.append({"role": "user", "content": hint})
        try:
            p = await ask(PERSON % json.dumps(role, ensure_ascii=False), messages)
        except Exception as e:  # noqa: BLE001
            end = f"person: {e!r}"[:200]
            break
        messages.append({"role": "assistant", "content": json.dumps(p, ensure_ascii=False)})
        moods.append(p.get("mood"))
        line = str(p.get("say") or "").strip()
        if line:
            fresh()
            b.bus.publish("voice/heard", {"text": line, "finished": True, "called": True}, kind="event")
            await settle()
            keep("person", line)
        if p.get("done") or not line:
            break
    for _ in range(50):  # a long job may still be out
        if not slow.jobs or time.monotonic() - now["t0"] > 45:
            break
        if not b.acting():
            fresh()
        await asyncio.sleep(1)
    await settle(15)
    if now["codes"] and talk and now["codes"] != talk[-1]["code"].split("\n---\n"):
        keep("the slow brain's answer came", "")
    due = [m for m in b.monitors.all.values() if m.kind == "at"][:1]
    for m in due:  # the time has come
        fresh()
        on = min(ahead * 3600 + max(0, m.spec - time.time()), 86000)  # their clock shows the time it was set for
        os.environ["TZ"] = f"LOC{'-' if on >= 0 else '+'}{int(abs(on)) // 3600}:{int(abs(on)) // 60 % 60:02d}:{int(abs(on)) % 60:02d}"
        time.tzset()
        said = m.source[m.source.find("wake("):][:300]
        b.monitors.all.pop(m.name, None)
        m.task.cancel()
        await b.monitors._call(m)
        await settle()
        keep("its own timer is due", said)
    print(json.dumps({"i": i, "end": end, "moods": moods, "talk": talk, "tokens": b.ctx.tokens(), "died": repr(brain.exception()) if brain.done() else None}, ensure_ascii=False), flush=True)
    shutil.rmtree(lamp.ROOT, ignore_errors=True)
    os._exit(0)


async def run(out, where="-", many="100", at_once="100"):
    if sys.platform != "darwin":
        sys.exit("needs macOS (sandbox-exec), to keep the code the model writes from your files")
    all_of_them = len(json.load(open(WHO)))  # many: a number, or the people's own numbers: 3,17,40
    who = [int(x) for x in many.split(",") if x] if "," in many else list(range(min(int(many), all_of_them)))
    n, room = len(who), asyncio.Semaphore(int(at_once))
    where = where if where == "-" else os.path.abspath(where)
    f, t = open(out, "w"), time.monotonic()

    async def go(k, i):
        async with room:
            return await talk_with(k, i)

    async def talk_with(k, i):
        await asyncio.sleep(min(k, int(at_once)) * .15)  # they do not all sit down in the same second
        p = await asyncio.create_subprocess_exec("sandbox-exec", "-p", FENCE, sys.executable, "-B", "-W", "ignore", __file__, "one", str(i), where, cwd=tempfile.gettempdir(),
                                                 stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=1 << 24)
        try:
            o, e = await asyncio.wait_for(p.communicate(), 420)
            d = json.loads(o.decode().strip().splitlines()[-1])
        except Exception as x:  # noqa: BLE001
            if p.returncode is None:
                p.kill()
                e = b""
            d = {"i": i, "end": f"broken: {x!r} {e.decode()[-300:]}", "talk": []}
        f.write(json.dumps(d, ensure_ascii=False) + "\n"); f.flush()
        return d
    ds = await asyncio.gather(*[go(k, i) for k, i in enumerate(who)])
    print(f"{n} talks in {time.monotonic() - t:.0f} s, {sum(len(d['talk']) for d in ds)} turns, not finished: {[(d['i'], d['end'][:160]) for d in ds if d['end'] != 'done']}")


# ---- judging ----------------------------------------------------------------
def as_text(c, d):
    lines = []
    for t in d["talk"]:
        did = [re.sub(r"^after\((\d+)", lambda m: f"after({m[1]} seconds = {int(m[1]) // 3600} h {int(m[1]) // 60 % 60} min {int(m[1]) % 60} s", x) for x in t["did"]]
        lines.append("\n".join([f"--- turn {t['n']}, the clock shows {t.get('clock', '?')}: " + (f'{c["who"].split(",")[0]} says: "{t["text"]}"' if t["kind"] == "person" else f'{t["kind"]} {t["text"]!r}'),
                                f"code:\n{t['code'] or '(none)'}", f"said aloud: {' '.join(t['said']) or '(nothing)'}", f"did: {'; '.join(did) or '(nothing)'}",
                                f"errors: {t['errors']}" if t["errors"] else "", f"state after: {json.dumps(t['state'])}; going on: {t['going_on']}"]))
    return "\n".join(lines)


async def judge(path):
    who, rows, gate = json.load(open(WHO)), [json.loads(l) for l in open(path)], asyncio.Semaphore(25)

    async def go(d):
        if not d["talk"]:
            return
        c = who[d["i"]]
        async with gate:
            try:
                d["verdict"] = await ask(JUDGE, [{"role": "user", "content": json.dumps({k: c.get(k) for k in ("who", "place", "city", "hour", "language", "style", "story", "remembers", "light",
                                         "volume", "noise_db")}, ensure_ascii=False) + "\n\n" + as_text(c, d)}], thinking=True)
            except Exception as e:  # noqa: BLE001
                d["verdict_error"] = repr(e)[:200]
    await asyncio.gather(*map(go, rows))
    with open(path, "w") as f:
        f.writelines(json.dumps(d, ensure_ascii=False) + "\n" for d in rows)
    print("judged", sum("verdict" in d for d in rows), "of", len(rows), [d["verdict_error"] for d in rows if "verdict_error" in d][:2])


def report(path):
    who, rows = json.load(open(WHO)), [json.loads(l) for l in open(path)]
    talk = [t for d in rows for t in d["talk"]]
    q = lambda x, p: sorted(x)[min(len(x) - 1, int(len(x) * p))] if x else float("nan")  # noqa: E731
    first = [t["first"] for t in talk if t["kind"] == "person" and t["first"]]
    long = [sum(map(len, t["said"])) for t in talk if t["said"]]
    print(f"{len(rows)} talks, {len(talk)} turns ({sum(t['kind'] == 'person' for t in talk)} said by people); first words: half under {q(first, .5):.2f} s, 9 of 10 under {q(first, .9):.2f}, slowest {max(first):.1f}")
    print(f"spoken: half under {q(long, .5)} characters, 9 of 10 under {q(long, .9)}; turns with an error {sum(bool(t['errors']) for t in talk)}; no word to a person {sum(t['kind'] == 'person' and not t['said'] for t in talk)}")
    moods = [m for d in rows for m in d.get("moods", [])[1:]]
    print("the person after a reply:", dict(collections.Counter(moods)), "| at the end:", dict(collections.Counter(d["moods"][-1] for d in rows if d.get("moods"))))
    v = [(d, d["verdict"]) for d in rows if d.get("verdict")]
    print("overall", {k: n for k, n in sorted(collections.Counter(x["overall"] for _, x in v).items())}, f"mean {statistics.mean(x['overall'] for _, x in v):.2f}")
    turns = [(d, t) for d, x in v for t in x["turns"]]
    kinds = collections.defaultdict(collections.Counter)
    for _, t in turns:
        kinds[t["kind"]][t["done"]] += 1
        kinds[t["kind"]]["poor"] += t.get("speech") == "poor"
        kinds[t["kind"]]["n"] += 1
    asked = [t for _, t in turns if t["done"] != "nothing asked"]
    print(f"asked for something {len(asked)}: done {sum(t['done'] == 'yes' for t in asked)}, partly {sum(t['done'] == 'partly' for t in asked)}, not {sum(t['done'] == 'no' for t in asked)}; "
          f"speech good {sum(t.get('speech') == 'good' for _, t in turns)} of {len(turns)}")
    for k, n in sorted(kinds.items(), key=lambda x: -x[1]["n"]):
        print(f"   {k:17} {n['n']:4}  done {n['yes']:3}  partly {n['partly']:3}  no {n['no']:3}  poor speech {n['poor']:3}")
    print("faults:", collections.Counter(f for _, t in turns for f in t.get("faults") or []).most_common())
    by = collections.defaultdict(list)
    for d, x in v:
        by[who[d["i"]]["theme"][:60]].append(x["overall"])
    for k, x in sorted(by.items(), key=lambda x: statistics.mean(x[1])):
        print(f"   {statistics.mean(x):.1f}  {k}")


if __name__ == "__main__":
    what, *rest = sys.argv[1:]
    if what == "report":
        report(*rest)
    else:
        asyncio.run({"make": make, "one": lambda i, w: one(int(i), w), "run": run, "judge": judge}[what](*rest))
