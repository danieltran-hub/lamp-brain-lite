"""The 529 shake, 12.5 s at 130 beats a minute: a hip on every beat, the head thrown to the other side, a dip in between. Its track is not ours: over.py makes
private/529.wav of it. Run on the lamp: demo/run. The speaker takes one program at a time, so the voice service pauses meanwhile."""

import asyncio
import math
import signal
import subprocess
import sys
import time
from pathlib import Path

for at in ("/opt/lite/brain", str(Path(__file__).resolve().parent.parent / "brain")):
    if Path(at).exists():
        sys.path.insert(0, at)
        break
import motion  # noqa: E402

BEAT = 6  # frames a beat
LOW, MID, HIGH = {"shoulder": -22, "elbow": -30, "nod": 14}, {"shoulder": 0, "elbow": 6, "nod": 2}, {"shoulder": 16, "elbow": 42, "nod": -18}
# from beat, shape, hip degrees, beats a side, how much further the head goes than the face needs, dip
PARTS = [
    [(0, MID, 0, 1, 0, 0), (1, LOW, 7, 1, 0.9, 3), (7, HIGH, 14, 2, 0.9, 2), (11, MID, 0, 1, 0, 0)],
    [(0, MID, 0, 1, 0, 0), (1, MID, 7, 1, 0.9, 3), (4, LOW, 14, 2, 0.9, 2), (8, HIGH, 7, 1, 0.9, 3), (13, MID, 0, 1, 0, 0)],
]
BEATS = (12, 14)  # of each part
SONG, LEAD, STEP_MS = "private/529.wav", 1.75, 77  # its file, seconds before the first beat of the dance, milliseconds a frame
LAG = 0.15  # seconds the body is behind what it is told
# Christmas: red, green, crimson, pine, scarlet, lime. The whole ring in one: red and green side by side make a yellow table.
# 120 is as bright as the light goes by itself (RING_CEILING)
XMAS = [(120, 0, 0), (0, 120, 10), (120, 0, 21), (0, 80, 28), (120, 16, 0), (33, 120, 0)]


def frames(part, beats: int, step_ms=STEP_MS, size=1.0) -> list[list[int]]:
    """The shapes flow into each other over two beats; the hips swell and fade within one."""
    now, hip, more, dip, out = dict.fromkeys(("shoulder", "elbow", "nod"), 0.0), 0.0, 0.0, 0.0, []
    total, phase = beats * BEAT, 0.0
    for i in range(total + 1):
        beat = i / BEAT
        _, shape, wide, side, extra, dips = [p for p in part if p[0] <= beat][-1]
        left = (total - i) / BEAT
        for joint in now:
            goal = shape[joint] if left > 2 else 0.0
            step = (goal - now[joint]) / (1.0 * BEAT)
            fast = motion.JOINTS[joint][4] * step_ms / 1000 * 0.5
            now[joint] += max(-fast, min(fast, step))
            now[joint] *= min(1.0, left / 1.0) if left < 1 else 1
        hip += max(-10 / BEAT, min(10 / BEAT, (wide if left > 1.5 else 0) - hip))
        more += (extra - more) / BEAT
        dip += ((dips if left > 1.5 else 0) - dip) / BEAT
        phase += math.pi / (side * BEAT)
        swing = math.sin(phase) * min(hip, 7 * side) * size
        down = math.cos(2 * math.pi * beat) * dip * size
        out.append({"turn": swing, "tilt": -swing * (1 + more), "shoulder": now["shoulder"] + down * 0.3, "elbow": now["elbow"] + down, "nod": now["nod"] - down * 0.5})
    out[0] = out[-1] = dict.fromkeys(motion.JOINTS, 0.0)
    return [motion._frame(f) for f in out]


async def play(path: str) -> tuple[subprocess.Popen, float]:
    """Starts the song; when its first sound is out, by this clock."""
    song = subprocess.Popen(["aplay", "-q", "-D", "device_speaker", "--buffer-time=100000", path])
    status = Path("/proc/asound/device_cmedia/pcm0p/sub0/status")
    for _ in range(600):
        if "RUNNING" in status.read_text():
            break
        if song.poll() is not None:
            raise RuntimeError("the speaker is taken")
        await asyncio.sleep(0.005)
    return song, time.monotonic()


async def dance_529(begins: float | None = None, leads: bool = True):
    """The 529 shake (529摇), the viral dance, with the whole body; 16 s. begins: when the music does, by the crystal, for several lamps at once; the one
    who leads plays it, all dance the same."""
    from bus import Bus
    one = BEAT * STEP_MS / 1000  # seconds a beat
    from robot import Robot
    bus = Bus("dancer")
    robot = Robot(bus, lambda *a: print(*a))
    robot.ends.listen("body/gesture")
    still, was = (robot.sense("life/state") or {}).get("still"), robot.sense("light/state") or {}
    await asyncio.sleep(0.5)
    robot.still(True)  # no ideas of its own in the middle
    song = None
    try:
        for _ in range(20):  # until what it is playing now is over
            if (up := await robot.move({"nod": 3, "hold": 1})) == "over":
                break
            await asyncio.sleep(1)
        print("getting up:", up)
        subprocess.run(["systemctl", "stop", "lite-voice"], check=True)
        await asyncio.sleep(1)
        robot.light("red", 5)
        path = Path(__file__).resolve().parent / SONG
        if begins is None:
            song, start = await play(str(path))
        else:
            import duet  # it imports this one
            sound = duet.mixed([path]) if leads else b""
            await asyncio.sleep(max(0, begins - duet.now() - 2))
            if leads:
                song = await duet.music(sound, begins)
            start = time.monotonic() + begins - duet.now()
        first = start + LEAD
        # the hip is out half a beat after a swing begins, and the lag later: that is to be on the beat
        for n, part in enumerate(PARTS):
            due = first + sum(BEATS[:n]) * one + one / 2 - LAG
            await asyncio.sleep(max(0, due - time.monotonic()))
            task = robot._act(f"brain-{5 + n}", {"move": {"name": f"brain-{5 + n}", "step_ms": STEP_MS, "frames": frames(part, BEATS[n])}}, all_of_it=True)
            for k in range(BEATS[n] // 2):
                robot.light_pixels([XMAS[(k + n * (BEATS[0] // 2)) % len(XMAS)]])
                beat = first + (sum(BEATS[:n]) + 2 * k + 2) * one
                await asyncio.wait({task}, timeout=max(0.01, beat - time.monotonic()))
            print("part", n + 1, await task)
        robot.light("warm", 5)
        robot.light_effect("rainbow", speed=2)
        print("bow:", await robot.move({"pose": "droop", "seconds": 0.5, "hold": 0.8}))
        if song:
            await asyncio.to_thread(song.wait, 10)
    finally:
        if song and song.poll() is None:
            song.kill()
        subprocess.run(["systemctl", "start", "lite-voice"])
        if not still:
            robot.still(False)
        robot.light(was.get("colour") or "warm", was.get("level") or 3)
        if not song or song.returncode == 0:  # over to the end: the rainbow stays a little, then its light from before
            robot.light_effect("rainbow", seconds=5, speed=2)
        await asyncio.sleep(0.5)
        bus.close()


async def main(start: str = "", does: str = "lead"):
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)  # stopped half way: tidy up all the same
    await dance_529(float(start) if start else None, does == "lead")


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
