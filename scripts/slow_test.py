"""Give the lamp's slow brain a job directly and watch what comes back. On the lamp, as root:
    slow_test.py "the task" ["guidance sent after 6 s"]
The result is acknowledged by the running brain, which also decides whether to say it."""
import asyncio
import sys
import time

sys.path[:0] = ["/opt/lite/brain"]
from bus import Bus  # noqa: E402


async def main() -> None:
    bus, t0, jid = Bus("slowtest"), time.monotonic(), f"t{int(time.time()) % 10000}"
    subs = {t: bus.subscribe(f"slow/{t}") for t in ("accepted", "update", "result")}
    bus.publish("slow/ask", {"id": jid, "task": sys.argv[1], "then": "only a test: pass, say nothing"}, kind="event")

    async def show(topic):
        async for m in subs[topic]:
            print(f"{time.monotonic() - t0:6.1f}s {topic}: {m.data}", flush=True)
            if topic == "result" and m.data.get("id") == jid:
                return

    async def steer():
        await asyncio.sleep(6)
        if len(sys.argv) > 2:
            bus.publish("slow/steer", {"id": jid, "text": sys.argv[2]}, kind="event")
    extra = [asyncio.ensure_future(x) for x in (show("accepted"), show("update"), steer())]
    try:
        await asyncio.wait_for(show("result"), 80)
    except asyncio.TimeoutError:
        print("no result within 80 s")
    for x in extra:
        x.cancel()


asyncio.run(main())
