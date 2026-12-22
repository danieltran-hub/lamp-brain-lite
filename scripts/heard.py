import asyncio, sys, time
sys.path.insert(0, "/opt/lite/brain")  # run on the lamp: inject a heard line, print what the lamp does
from bus import Bus
async def main(text):
    bus = Bus("livetest")
    st = bus.subscribe("voice/state"); g = bus.subscribe("body/gesture"); lc = bus.subscribe("light/state")
    await asyncio.sleep(0.5)
    t0 = time.monotonic()
    bus.publish("voice/heard", {"text": text, "finished": True}, kind="event")
    seen = set(); end = t0 + 15
    while time.monotonic() < end:
        for name, s in (("voice", st), ("gesture", g), ("light", lc)):
            while not s.queue.empty():
                m = s.queue.get_nowait(); key = (name, str(m.data))
                if key not in seen:
                    seen.add(key); print(f"+{(time.monotonic()-t0)*1000:5.0f}ms {name}: {m.data}")
        await asyncio.sleep(0.02)
asyncio.run(main(sys.argv[1]))
