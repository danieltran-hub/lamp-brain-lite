"""Run the real brain against a simulated lamp: `python3 brain/sim.py [script.txt]`.

A temporary bus with a fake voice-io (prints speech as it streams, with timing), a fake
body (mood socket) and a fake light. Script lines (default: SCRIPT below):
    say: <words>         a person says it (voice/heard, finished)
    touch                a head touch
    pub: <topic> <json>  any bus message
    wait: <seconds>
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

ROOT = tempfile.mkdtemp(prefix="lb", dir="/tmp")  # short: unix socket paths are <104 bytes
os.environ["PAI_BUS_ROOT"] = ROOT
os.environ.setdefault("BRAIN_STATE", os.path.join(ROOT, "state"))
os.environ["BODY_MOOD_SOCK"] = os.path.join(ROOT, "mood.sock")
os.environ.setdefault("IDLE_S", "3")
sys.path.insert(0, str(Path(__file__).parent))

from brain import Brain, log  # noqa: E402
from bus import Bus  # noqa: E402
from llm import load_env  # noqa: E402

SCRIPT = """
say: hey lamp, how are you doing today?
wait: 6
say: can you turn the light blue and do a little dance?
wait: 8
say: my name is Tung, and I like jazz.
wait: 6
say: what's seventeen times twenty three?
wait: 6
touch
wait: 6
say: if it gets dark in the room, switch your light to warm for me, okay?
wait: 8
pub: room/presence {"someone": false, "nobody_s": 30}
wait: 2
say: what's my name and what music do I like?
wait: 8
"""

T = {"inject": time.monotonic()}


def stamp() -> str:
    return f"+{(time.monotonic() - T['inject']) * 1000:5.0f}ms"


async def fake_voice(bus: Bus) -> None:
    sub = bus.subscribe("voice/say_stream")
    started: dict[str, bool] = {}
    async for m in sub:
        d = m.data
        if not started.get(d["id"]) and d["text"]:
            started[d["id"]] = True
            print(f"    {stamp()} 🔊 first words", flush=True)
        if d["text"]:
            print(f"    {stamp()} 🔊 {d['text']!r}", flush=True)
        if d.get("end"):
            bus.publish("voice/say_done", {"id": d["id"], "result": "interrupted" if d.get("cancel") else "spoken"},
                        kind="event")


async def fake_body_and_light(bus: Bus) -> None:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    s.bind(os.environ["BODY_MOOD_SOCK"])
    s.setblocking(False)
    light = bus.subscribe("light/command")
    loop = asyncio.get_running_loop()

    async def body():
        while True:
            data = await loop.sock_recv(s, 65536)
            print(f"    {stamp()} 🦾 {data.decode()}", flush=True)
            bus.publish("body/gesture", {"state": "over"}, kind="event")

    async def lights():
        async for m in light:
            print(f"    {stamp()} 💡 {m.data}", flush=True)
            bus.publish("light/state", m.data, kind="latest")
    await asyncio.gather(body(), lights())


async def fake_camera(bus: Bus) -> None:
    """Answers camera/see with the .jpg files of $SIM_FRAMES, in name order."""
    files = sorted(Path(os.environ["SIM_FRAMES"]).glob("*.jpg")) if os.environ.get("SIM_FRAMES") else []
    async for m in bus.subscribe("camera/see"):
        got = files[:int(m.data["frames"])]
        print(f"    {stamp()} 📷 {m.data} -> {len(got)} frames", flush=True)
        if not got:
            bus.publish("camera/frame", {"id": m.data["id"], "n": 0, "why": "no camera here"}, kind="event")
        for i, f in enumerate(got):
            bus.publish("camera/frame", {"id": m.data["id"], "i": i, "n": len(got),
                                         "ago_s": round(3 - 3 * i / max(1, len(got) - 1), 1),
                                         "jpeg": base64.b64encode(f.read_bytes()).decode()}, kind="event")


async def fake_slow(bus: Bus) -> None:
    """Answers slow/ask after 6 s with $SIM_SLOW (or a stock answer), with an update on the way."""
    extra: list[str] = []

    async def steers():
        async for m in bus.subscribe("slow/steer"):
            print(f"    {stamp()} 🐢 steered: {m.data}", flush=True)
            extra.append(m.data["text"])

    async def stops():
        async for m in bus.subscribe("slow/stop"):
            print(f"    {stamp()} 🐢 stop: {m.data}", flush=True)
    asyncio.ensure_future(steers())
    asyncio.ensure_future(stops())
    async for m in bus.subscribe("slow/ask"):
        d = m.data
        print(f"    {stamp()} 🐢 asked: {d}", flush=True)
        bus.publish("slow/accepted", {"id": d["id"], "ahead": 0}, kind="event")
        bus.publish("slow/state", {"jobs": [{"id": d["id"], "task": d["task"], "status": "running"}]}, kind="latest")
        await asyncio.sleep(2)
        bus.publish("slow/update", {"id": d["id"], "task": d["task"][:60], "text": "comparing prices on three shops", "minutes": 0.1}, kind="event")
        await asyncio.sleep(5)
        text = os.environ.get("SIM_SLOW", "The Xiaomi Smart Fan 2 Lite is the best pick: 31 decibels and about 45 dollars at Tiki.")
        bus.publish("slow/result", {"id": d["id"], "task": d["task"], "then": d["then"], "status": "done", "minutes": 0.2,
                                    "text": text + (f" It took into account: {'; '.join(extra)}." if extra else "")}, kind="event")


async def run_script(bus: Bus, script: str) -> None:
    await asyncio.sleep(1)
    for raw in script.strip().splitlines():
        cmd, _, arg = raw.partition(":")
        cmd, arg = cmd.strip(), arg.strip()
        if cmd == "wait":
            await asyncio.sleep(float(arg))
            continue
        T["inject"] = time.monotonic()
        print(f"\n>>> {raw}", flush=True)
        if cmd == "say":
            bus.publish("voice/heard", {"text": arg, "finished": True}, kind="event")
        elif cmd == "touch":
            bus.publish("controls/touch", {"kind": "tap"}, kind="event")
        elif cmd == "pub":
            topic, _, payload = arg.partition(" ")
            bus.publish(topic, json.loads(payload), kind="latest")


async def main() -> None:
    script = Path(sys.argv[1]).read_text() if len(sys.argv) > 1 else SCRIPT
    env = load_env(str(Path(__file__).parent.parent / ".env")) | dict(os.environ)
    sim_bus = Bus("sim")
    sim_bus.publish("voice/state", {"state": "resting"}, kind="latest")
    brain = Brain(env)
    tasks = [asyncio.ensure_future(x) for x in
             (brain.run(), fake_voice(sim_bus), fake_body_and_light(sim_bus), fake_camera(sim_bus), fake_slow(sim_bus))]
    try:
        await run_script(sim_bus, script)
        await asyncio.sleep(2)
        print("\n=== monitors:", [m.describe() for m in brain.monitors.all.values()])
        print("=== memory now:", brain.memory.items)
        print("=== context tokens:", brain.ctx.tokens())
        if os.environ.get("SIM_COMPACT"):
            info = await brain.ctx.compact(brain.deep, brain.kernel_state())
            print("=== compacted:", info)
            print("=== memory:", brain.memory.render())
            print("=== summary:", brain.memory.summary)
    finally:
        for t in tasks:
            t.cancel()
        brain.bus.close()
        sim_bus.close()
        shutil.rmtree(ROOT, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
