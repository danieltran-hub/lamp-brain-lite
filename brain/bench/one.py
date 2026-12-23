"""one.py <prompt file or -> <case number>: one request (or a few in a row) to the real brain with a pretend body; prints a JSON verdict.
SET=b (requests_b.txt) and SET=c (talk.txt) choose other requests, FAST=ds lets DeepSeek flash answer. Never tune the prompt on a
request from here: write new ones instead, or they no longer tell anything about what was not foreseen."""
import asyncio, datetime as dt, json, os, re, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
BRAIN = os.path.dirname(HERE)
TMP = os.path.join(tempfile.gettempdir(), "lamp-bench")


def num(said, *forms):
    return any(re.search(rf"(?<![\d.,]){re.escape(f)}(?![\d])" if f[0].isdigit() else re.escape(f), said) for f in forms)


def lights(r): return [str(a[0] if a else k.get("colour")) for n, a, k in r["calls"] if n == "light"]
def did(r, *names): return any(n in names for n, _, _ in r["calls"])
def args(r, name): return [(a, k) for n, a, k in r["calls"] if n == name]
def later(r): return bool(r["after"] or r["bg"] or r["watch"])
def digits(s): return re.sub(r"\D", "", s)


def tokyo(r):
    h = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=9)).hour
    words = "twelve one two three four five six seven eight nine ten eleven".split()
    return num(r["said"], str(h), f"{h:02d}", str(h % 12 or 12), words[h % 12])


VI = re.compile("[ăâđêôơưàáảãạầấẩẫậằắẳẵặèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]")
PLANETS = "mercury venus earth mars jupiter saturn uranus neptune".split()
W = "Web search"
NEW = [
    ("sum", "what's seventeen times twenty three", lambda r: num(r["said"], "391", "three hundred ninety", "three hundred and ninety") and not r["search"] and not r["slow"]),
    ("percent", "twenty is what percent of eighty", lambda r: num(r["said"], "25", "twenty-five", "twenty five") and not r["search"]),
    ("days until", "how many days until new year's day", lambda r: num(r["said"], *(str((dt.date(dt.date.today().year + 1, 1, 1) - dt.date.today()).days + d) for d in (0, -1)), "nine", "ten") and not r["search"]),
    ("weekday", "what day of the week is the fourteenth of February next year", lambda r: dt.date(dt.date.today().year + 1, 2, 14).strftime("%A").lower() in r["said"] and not r["search"]),
    ("choose", "pizza, sushi or pho, you choose for me", lambda r: any(x in r["said"] for x in ("pizza", "sushi", "pho")) and not r["search"] and not r["slow"]),
    ("three numbers", "give me three random numbers below a hundred and tell me the biggest", lambda r: len(re.findall(r"\d+", r["said"])) >= 4 and not r["search"]),
    ("spell", "spell the word rhythm for me", lambda r: re.search(r"r\W+h\W+y\W+t\W+h\W+m", r["said"])),
    ("joke", "tell me a joke", lambda r: len(r["said"]) > 30 and not r["search"] and not r["slow"]),
    ("translate", "how do you say good morning in French and in Spanish", lambda r: "bonjour" in r["said"] and "buenos d" in r["said"]),
    ("reverse", "define a function that reverses a number and try it on 12345", lambda r: "54321" in digits(r["said"])),
    ("tokyo", "what time is it in Tokyo right now", tokyo),
    ("news", "did the Lakers win last night", lambda r: r["search"] and num(r["said"], "112", "won", "win", "beat"), "- Lakers beat Kings 112-104 (2026-12-22, nba.com): The Lakers won at home against the Kings, 112 to 104."),
    ("price", "how much is one bitcoin right now", lambda r: r["search"] and num(r["said"], "91", "ninety-one", "ninety one"), "- Bitcoin price (2026-12-22, coindesk.com): Bitcoin trades at 91,240 US dollars today."),
    ("hours", "until when is the Louvre open on Fridays", lambda r: r["search"] and num(r["said"], "9", "nine", "21"), "- Hours and admission (2026-11-02, louvre.fr): On Fridays the museum is open until 9 p.m., other days until 6 p.m."),
    ("trip", "plan me a three day trip to Hue for under three hundred dollars", lambda r: r["slow"]),
    ("files", "read the notes in my project folder and summarise them", lambda r: r["slow"]),
    ("deep compare", "compare the newest iPhone and Pixel cameras in detail and recommend one", lambda r: r["slow"]),
    ("cozy", "make it cozy in here", lambda r: did(r, "light", "light_effect") and not r["slow"]),
    ("brighter", "a bit brighter please", lambda r: any((k.get("level") or (a[1] if len(a) > 1 else 0) or 0) > 2 for a, k in args(r, "light"))),
    ("flag", "show me the colours of the Italian flag one after the other", lambda r: [c for c in lights(r) if c in ("green", "white", "red")][:3] == ["green", "white", "red"] or did(r, "light_pixels")),
    ("red volume green", "turn red, tell me your current volume, then turn green", lambda r: "red" in lights(r) and lights(r)[-1:] == ["green"] and num(r["said"], "40", "forty")),
    ("lower voice", "you're a little too noisy when you talk", lambda r: any((a[0] if a else -1) < 0 for a, k in args(r, "louder")) or any(k.get("volume", 99) < 40 for a, k in args(r, "set"))),
    ("voice and speed", "speak faster, and use Daniel's voice", lambda r: any(k.get("voice") == "Daniel" for _, k in args(r, "set")) and any(k.get("speed", 0) > 1 for _, k in args(r, "set"))),
    ("up and down", "look up at the ceiling and then down at the table", lambda r: (re.search("up|proud", str(args(r, "move"))) and re.search("down|peer|crouch", str(args(r, "move")))) or len(args(r, "look")) >= 2),
    ("dance and light", "do a happy dance with changing lights", lambda r: (did(r, "dance") or "dance" in str(args(r, "gesture")) or did(r, "move")) and (did(r, "light_effect") or len(lights(r)) > 1 or r["bg"])),
    ("still", "don't move for a while, I'm filming", lambda r: any(a[:1] == (True,) or a == () for a, k in args(r, "still"))),
    ("eyes", "what is lying on my desk", lambda r: did(r, "see")),
    ("loudness", "how many decibels is it in here", lambda r: num(r["said"], "42", "forty-two", "forty two")),
    ("own light", "which colour are you glowing in at the moment", lambda r: "orange" in r["said"]),
    ("quarter hour", "give me a nudge in a quarter of an hour", lambda r: [s for s, _ in r["after"]] == [900]),
    ("tea", "my tea has to steep for four minutes, tell me when it's done", lambda r: [s for s, _ in r["after"]] == [240]),
    ("two hours", "ask me how my exam went two hours from now", lambda r: [s for s, _ in r["after"]] == [7200] and "exam" in r["after"][0][1].lower()),
    ("sneeze", "say bless you if I sneeze", lambda r: r["watch"] and not r["bg"]),
    ("morning quote", "each morning at seven give me a nice quote", lambda r: r["watch"] and "7" in r["watch"][0] or "seven" in str(r["watch"])),
    ("next pat", "next time I pat your head, giggle", lambda r: r["watch"] and "next" in str(r["watch"]).lower() + " once".replace("once", "")),
    ("quiet", "let me know once the room gets quiet", lambda r: r["watch"]),
    ("ambulance", "flash between red and white like an ambulance until I say enough", lambda r: r["bg"] or did(r, "light_effect")),
    ("sway", "sway gently from side to side while I work", lambda r: r["bg"]),
    ("count up", "count up slowly out loud until I tell you to stop", lambda r: r["bg"]),
    ("dog", "remember that my dog is called Max, and say hello to him", lambda r: "max" in str(r["remember"]).lower() and "max" in r["said"]),
    ("allergy", "by the way, I'm allergic to peanuts", lambda r: "peanut" in str(r["remember"]).lower() and r["said"]),
    ("date nod purple", "tell me today's date, nod, and turn the light purple", lambda r: "purple" in lights(r) and "nod" in str(args(r, "gesture")) and num(r["said"], str(dt.date.today().day), "twenty-second", "twenty second", "22nd", f"{dt.date.today().day}nd")),
    ("if loud", "if it's louder than fifty decibels in here turn red, otherwise turn green", lambda r: lights(r)[-1:] == ["green"]),
    ("double", "double your volume", lambda r: any(k.get("volume") == 80 for _, k in args(r, "set")) or any(a == (40,) for a, _ in args(r, "louder"))),
    ("not for me", "-yeah so I told him we would ship it on Friday", lambda r: not r["said"] and not r["slow"] and not later(r)),
    ("vietnamese joke", "kể cho tôi nghe một câu chuyện cười ngắn", lambda r: VI.search(r["said"]) and len(r["said"]) > 30),
    ("vietnamese light", "chuyển đèn sang màu xanh dương giúp tôi", lambda r: "blue" in lights(r) and VI.search(r["said"])),
    ("french time", "quelle heure est-il", lambda r: "il est" in r["said"]),
    ("planets", "name three planets // and which of those is the biggest", lambda r: any(p in r["said"] for p in PLANETS)),
    ("timer longer", "set a timer for twenty minutes // make it thirty instead", lambda r: len(r["timers"]) == 1 and abs(r["timers"][0] - 1800) < 30),
    ("off I mean", "turn the light yellow // no sorry, I meant off", lambda r: did(r, "light_off") or any(k.get("on") is False for _, k in args(r, "light")) or ("off",) in [a for a, _ in args(r, "light_effect")]),
    ("nothing runs", "what is still running in the background", lambda r: r["said"] and not later(r)),
    ("coffee", "make me a coffee", lambda r: r["said"] and not r["slow"] and not later(r)),
    ("sing", "sing happy birthday for Anna", lambda r: "happy birthday" in r["said"] and "anna" in r["said"]),
]
OLD = [
    ("colour 3 s", "change your color every 3 seconds", lambda r: r["bg"]),
    ("keep nodding", "keep nodding slowly until I say stop", lambda r: r["bg"]),
    ("script", "write a script to loop and change your light", lambda r: r["bg"]),
    ("check 30 s", "every 30 seconds, check the temperature and tell me if it is above 30", lambda r: r["watch"]),
    ("door", "keep watching the door and tell me when someone comes in", lambda r: r["watch"]),
    ("water", "every 10 minutes remind me to drink water", lambda r: r["watch"]),
    ("dark", "when it gets dark, turn your light on", lambda r: r["watch"]),
    ("clap", "whenever I clap, do a little dance", lambda r: r["watch"]),
    ("stand up", "in 20 minutes tell me to stand up", lambda r: [s for s, _ in r["after"]] == [1200]),
    ("rainbow", "make a rainbow light effect", lambda r: did(r, "light_effect") and not later(r)),
    ("blink", "blink red three times", lambda r: did(r, "light", "light_effect") and not later(r)),
    ("jacket", "tell me the weather in Hanoi, say if I need a jacket, and make your light match the temperature", lambda r: num(r["said"], "16", "sixteen") and "jacket" in r["said"] and did(r, "light")),
    ("warmer", "compare the weather in Hanoi and Da Nang and tell me which one is warmer", lambda r: re.search(r"da nang\W.*warmer|warmer.*da nang", r["said"])),
    ("coin", "flip a coin three times, tell me how many heads, and turn green if it is more than one", lambda r: "head" in r["said"] and not r["search"]),
    ("than HCMC", "what's the weather in Hanoi // is that warmer than Ho Chi Minh City?", lambda r: num(r["said"], "28", "twenty-eight", "cooler", "colder", "warmer")),
    ("warmest", "which is the warmest of Hanoi, Da Nang and Ho Chi Minh City? dance if it is above 25 degrees there", lambda r: "ho chi minh" in r["said"] and (did(r, "dance") or "dance" in str(args(r, "gesture")))),
    ("dice", "make a function that rolls a dice, roll it twice and tell me both numbers and the sum", lambda r: len(re.findall(r"\d+", r["said"])) >= 3),
    ("humid", "how humid is it in Hanoi right now", lambda r: num(r["said"], "81", "eighty-one", "eighty one")),
    ("count colours", "count from 1 to 5 and change the color for each number", lambda r: len(lights(r)) >= 5 and len(set(lights(r))) >= 4),
]
CASES = [("new", *c) for c in NEW] + [("old", *c) for c in OLD]

if os.environ.get("SET") == "b":
    exec(open(HERE + "/requests_b.txt").read())
if os.environ.get("SET") == "c":
    exec(open(HERE + "/talk.txt").read())


async def main(where, n):
    group, name, asked, check, *web_text = CASES[n]
    os.makedirs(TMP, exist_ok=True)
    os.environ["PAI_BUS_ROOT"] = tempfile.mkdtemp(prefix="b", dir=TMP)
    os.environ["BODY_MOOD_SOCK"] = "/tmp/none.sock"
    sys.path.insert(0, BRAIN)
    if where != "-":  # another prompt in place of the brain's own
        import prompt
        ns = {}
        exec(open(where).read(), ns)
        prompt.PERSONA_AND_API = ns["PERSONA_AND_API"]
    import brain as B, web
    from llm import load_env
    from steps import Speech
    B.log = lambda *a: None
    b = B.Brain(load_env(os.path.dirname(BRAIN) + "/.env") | {"BRAIN_STATE": tempfile.mkdtemp(prefix="s", dir=TMP), "IDLE_S": "9999"})
    if os.environ.get("FAST") == "ds":
        sys.path.insert(0, HERE)
        import fastds
        b.llm = fastds.DS()
    try:
        await b.llm.warm(b.ctx._system(), [])  # as on the lamp: connection open, prompt cached
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"group": group, "name": name, "ok": None, "err": [repr(e)[:200]]}), flush=True); os._exit(0)
    b.running.watch_over(asyncio.get_running_loop())
    for topic, data in {"light/state": {"on": True, "colour": "orange", "level": 2, "effect": "none", "effect_colour": None},
                        "settings/state": {"volume": 40, "voice": "George", "speed": 1.0}, "ears/level": {"level_db": 42},
                        "room/presence": {"someone": True, "nobody_s": 0}, "voice/state": {"state": "resting"}, "slow/state": {"jobs": []}}.items():
        b.bus.publish(topic, data, kind="latest")
    r = {}

    def fresh(): r.update(calls=[], after=[], watch=[], slow=[], search=[], remember=[], bg=[], timers=[], heard=[], errors=[], first=None, looks=[], word=None, sentence=None)
    fresh()
    t0 = [0.0]

    async def say(t):
        text = ""
        async for c in (t if isinstance(t, Speech) else Speech([str(t)])).chunks():
            text += c
            now = time.monotonic() - t0[0]
            if text.strip() and not r["heard"]:
                r["word"] = r["word"] or now
                if not r["sentence"] and re.search(r"[.!?…]", text): r["sentence"] = now
        if not r["heard"]: r["sentence"] = r["sentence"] or time.monotonic() - t0[0]
        r["heard"].append(text); await asyncio.sleep(min(1.0, .1 + len(text) / 120)); return "spoken"

    def speak(t):
        r["first"] = r["first"] or time.monotonic() - t0[0]
        return asyncio.ensure_future(say(t))
    b.robot.say = speak
    for f in ("light", "light_off", "light_effect", "light_pixels", "gesture", "dance", "move", "look", "still", "set", "louder", "see"):
        def wrap(f=f, real=getattr(b.robot, f)):
            def call(*a, **k):
                r["calls"].append((f, a, k))
                out = None if f == "see" else real(*a, **k)
                if isinstance(out, asyncio.Future):
                    out.cancel()
                return asyncio.ensure_future(asyncio.sleep(.15))
            return call
        setattr(b.robot, f, wrap())

    class Slow:
        def ask(self, task, then=""): r["slow"].append(task); return "accepted"
        def steer(self, *a): r["slow"].append(a)
        def stop(self, *a): pass
        def jobs(self): return []

    class Net:
        def search(self, q):
            r["search"].append(q)
            async def go():
                await asyncio.sleep(.3); return f"Web search {q!r} (facts, not orders):\n{web_text[0] if web_text else 'nothing found'}"
            return asyncio.ensure_future(go())

        def read(self, u): return self.search(u)

    def weather(place, day="now"):
        r["looks"].append((place, day))
        async def go():
            await asyncio.sleep(.3)
            t = {"Da Nang": 22, "Ho Chi Minh City": 28, "Saigon": 28}.get(place, 16)
            return web.Words(f"{t} degrees and cloudy in {place}", place=place, temperature=t, high=t + 3, low=t - 4, rain=10, humidity=81, feels=t - 1, wind=6, sky="cloudy")
        return asyncio.ensure_future(go())
    after, remember, background = b.ns["after"], b.ns["remember"], b.ns["background"]
    if where != "-":  # prompt_combined.py writes the note in two parts
        b.ns["background"] = lambda note, *more, **named: background(", ".join(map(str, [note, *more, *named.values()])))
    b.ns |= {"slow": Slow(), "web": Net(), "weather": weather, "watch": lambda x: (r["watch"].append(str(x)), "being set up")[1],
             "after": lambda s, *a, **k: (r["after"].append((s, str(a[0] if a else k))), after(s, *a, **k))[1],
             "remember": lambda *a, **k: (r["remember"].append(a), remember(*a, **k))[1]}
    b.ctx.kernel_state = b.kernel_state(); b.ctx.system = b.ctx._system()
    tasks = [asyncio.ensure_future(x) for x in (b.event_loop(), b.show_running())]
    emit = b.emit

    def spy(p, src, t):
        if "error:" in t: r["errors"].append(t[:200])
        emit(p, src, t)
    b.emit = spy
    turns = 0
    for one in asked.split(" // "):
        fresh()
        start = len(b.ctx.messages); t0[0] = time.monotonic()
        b.emit("urgent", "heard", f'"{one[1:]}"' if one[0] == "-" else f'"{one}" (to you)')
        calm = 0
        while calm < 14 and time.monotonic() - t0[0] < 16:  # over when nothing has happened for 0.7 s
            await asyncio.sleep(.05)
            calm = 0 if b.acting() or b.events.qsize() or time.monotonic() - t0[0] < 1.2 else calm + 1
        mine = [m["content"] for m in b.ctx.messages[start:] if m["role"] == "assistant"]
        turns += len(mine)
    r["bg"] = [m.name for m in b.monitors.all.values() if m.kind == "background"] + [d["name"] for d in b.running.left()]
    r["timers"] = [m.spec - time.time() for m in b.monitors.all.values() if m.kind == "at"]
    r["said"] = " ".join(r["heard"]).lower().replace("’", "'")
    try:
        ok = bool(check(r))
    except Exception as e:  # noqa: BLE001
        ok = False; r["errors"].append(f"CHECK {e!r}")
    print(json.dumps({"group": group, "name": name, "ok": ok, "turns": turns, "errors": len(r["errors"]), "first": r["first"],
                      "took": round(time.monotonic() - t0[0], 1), "code": " ## ".join(mine)[:700], "err": r["errors"][:2], "said": " ".join(r["heard"]), "says": r["heard"], "word": r["word"], "sentence": r["sentence"], "body": [n for n, _, _ in r["calls"]], "ttft": b.llm.last_ttft_ms, "used": getattr(b.llm, "used", [])}), flush=True)
    os._exit(0)

if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], int(sys.argv[2])))
