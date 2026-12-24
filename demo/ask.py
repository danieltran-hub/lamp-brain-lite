"""Run on a lamp by demo/run: asks its brain for the dance for two, tells how it went, and stops it when this program's input ends.

  ask.py [the other lamp's name]"""

import asyncio
import os
import sys
import threading

sys.path.insert(0, "/opt/lite/brain")
from bus import Bus  # noqa: E402


async def main(to: str = "") -> int:
    bus, loop, cut = Bus("dance_ask"), asyncio.get_running_loop(), asyncio.Event()

    def leash():
        while os.read(0, 1000):  # not sys.stdin: Python cannot close it at the end while it is being read
            pass
        loop.call_soon_threadsafe(cut.set)
    threading.Thread(target=leash, daemon=True).start()
    over = bus.subscribe("dance/over")
    bus.publish("dance/ask", {"to": to}, kind="event")
    end, ended = asyncio.ensure_future(over.recv(120)), asyncio.ensure_future(cut.wait())
    try:
        await asyncio.wait({end, ended}, return_when=asyncio.FIRST_COMPLETED)
        if not end.done():
            bus.publish("dance/stop", {}, kind="event")
            await asyncio.wait({end}, timeout=20)
        d = end.result().data if end.done() and not end.exception() else {"danced": False, "what": "no word from the brain"}
        print("done with" if d["danced"] else "not done:", d["what"], flush=True)
        return 0 if d["danced"] else 3
    finally:
        bus.close()


if __name__ == "__main__":
    sys.exit(asyncio.run(main(*sys.argv[1:])))
