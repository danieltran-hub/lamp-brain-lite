"""A dance for a video, 14.6 s at 131.6 beats a minute: a hip on every beat, the head thrown to the other side, a dip in
between, to its own song (song.py). Run on the lamp: demo/run. The speaker takes one program at a time, so the voice service pauses meanwhile."""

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
    [(0, MID, 0, 1, 0, 0), (1, LOW, 7, 1, 0.9, 3), (7, HIGH, 14, 2, 0.9, 2), (11, LOW, 7, 1, 0.9, 3), (15, MID, 0, 1, 0, 0)],
    [(0, MID, 0, 1, 0, 0), (1, MID, 7, 1, 0.9, 3), (5, LOW, 14, 2, 0.9, 2), (9, HIGH, 7, 1, 0.9, 3), (14, HIGH, 0, 1, 0, 0), (15, MID, 0, 1, 0, 0)],
]
# the other dance, for a track of 12.5 s at 130 beats a minute
SHORT = [
    [(0, MID, 0, 1, 0, 0), (1, LOW, 7, 1, 0.9, 3), (7, HIGH, 14, 2, 0.9, 2), (11, MID, 0, 1, 0, 0)],
    [(0, MID, 0, 1, 0, 0), (1, MID, 7, 1, 0.9, 3), (4, LOW, 14, 2, 0.9, 2), (8, HIGH, 7, 1, 0.9, 3), (13, MID, 0, 1, 0, 0)],
]
# the back stays as it stands: only hips and head, against each other. (beat, head, hips): where they are on that beat. The body drops a move
# when the head is over 13 degrees behind for 0.2 s: in a long sweep that is at some 75 degrees a second, so -60 to 60 takes four beats, and a
# hit on every beat is 14 each way


def hits(start, n, side=1):
    return [(start + i, side * 14 * (-1) ** i, -side * 8 * (-1) ** i) for i in range(n)]


HARD = [
    [(0, 0, 0), (2, -8, 4), (4, 0, 0), *hits(5, 7), (12, 0, 0), (14, -60, 26), (18, 60, -26), (20, 0, 0)],
    [(0, 0, 0), *hits(1, 7, -1), (8, 0, 0), (9, 26, -14), (11, -26, 14), (13, 26, -14), (15, -13, 7), (16, 0, 0)],
    [(0, 0, 0), *hits(1, 7), (8, 0, 0), (10, 60, -26), (14, -60, 26), (16, 0, 0)],
    [(0, 0, 0), (2, -60, 26), (6, 60, -26), (8, 0, 0), *hits(9, 7, -1), (16, 0, 0)],
]
# to an 8-bit song: big slow sways, a bar each, in the tune in three (four beats a side at first, so that the hip is out as the bar begins);
# quick hips for Jingle Bells
JOLLY = [
    [(0, MID, 0, 4, 0, 0), (1, MID, 12, 2, 0.9, 0), (6, LOW, 12, 2, 0.9, 0), (11, HIGH, 12, 2, 0.9, 0)],
    [(0, MID, 0, 1, 0, 0), (1, LOW, 7, 1, 0.9, 3), (8, MID, 7, 1, 0.9, 3), (15, MID, 0, 1, 0, 0)],
    [(0, MID, 0, 1, 0, 0), (1, HIGH, 7, 1, 0.9, 3), (6, MID, 7, 1, 0.9, 3), (10, LOW, 7, 1, 0.9, 3), (15, MID, 0, 1, 0, 0)],
    [(0, MID, 0, 4, 0, 0), (1, HIGH, 12, 2, 0.9, 0), (6, LOW, 12, 2, 0.9, 0), (11, HIGH, 12, 2, 0.9, 0)],
]
# song: its file, seconds before the first beat of the dance, milliseconds a frame, the parts and their beats
SHOWS = {"own": ("dance.wav", 4 * 0.456, 76, PARTS, (16, 16)), "529": ("private/529.wav", 1.75, 77, SHORT, (12, 14)),
         "hips": ("private/hips.wav", 1.75, 77, HARD, (20, 16, 16, 16)),
         "xmas": ("xmas.wav", 4 * 0.462, 77, JOLLY, (16,) * 4)}
FESTIVE = ("529", "xmas")  # red and green, and a rainbow to end with
LAG = 0.15  # seconds the body is behind what it is told
COLOURS = ["pink", "yellow", "cyan", "purple"]
# Christmas: red, green, crimson, pine, scarlet, lime. The whole ring in one: red and green side by side make a yellow table.
# 120 is as bright as the light goes by itself (RING_CEILING)
XMAS = [(120, 0, 0), (0, 120, 10), (120, 0, 21), (0, 80, 28), (120, 16, 0), (33, 120, 0)]


def thrown(part) -> list[list[int]]:
    """From beat to beat: at an even speed with short soft ends, or the middle would be too quick for the motor. Ends a frame early: room to be on time for the next part."""
    out = []
    for (a, *was), (b, *to) in zip(part, part[1:]):
        soft = 0.2 if b - a == 1 else 0.12
        for i in range((b - a) * BEAT):
            t = i / ((b - a) * BEAT)
            k = min(t, 1 - t)
            k = k * k / (2 * soft * (1 - soft)) if k < soft else (k - soft / 2) / (1 - soft)
            head, hips = (p + (q - p) * (k if t <= 0.5 else 1 - k) for p, q in zip(was, to))
            out.append(motion._frame(dict.fromkeys(motion.JOINTS, 0.0) | {"tilt": head, "turn": hips}))
    return out[:-1] + [[0] * 5]


def frames(part, beats=16, step_ms=76, size=1.0) -> list[list[int]]:
    """The shapes flow into each other over two beats; the hips swell and fade within one."""
    if len(part[0]) == 3:
        return thrown(part)
    way, now, hip, more, dip, out = [], dict.fromkeys(("shoulder", "elbow", "nod"), 0.0), 0.0, 0.0, 0.0, []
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


async def show_of(show: str):
    from bus import Bus
    file, lead, step_ms, parts, beats = SHOWS[show]
    one = BEAT * step_ms / 1000  # seconds a beat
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
        robot.light("red" if show in FESTIVE else "white", 5)
        song, start = await play(str(Path(__file__).resolve().parent / file))
        first = start + lead
        # the hip is out half a beat after a swing begins, and the lag later: that is to be on the beat
        for n, part in enumerate(parts):
            due = first + sum(beats[:n]) * one + (0 if len(parts[0][0]) == 3 else one / 2) - LAG
            await asyncio.sleep(max(0, due - time.monotonic()))
            task = robot._act(f"brain-{5 + n}", {"move": {"name": f"brain-{5 + n}", "step_ms": step_ms, "frames": frames(part, beats[n], step_ms)}}, all_of_it=True)
            for k in range(beats[n] // 2):
                if show in FESTIVE:
                    robot.light_pixels([XMAS[(k + n * (beats[0] // 2)) % len(XMAS)]])
                else:
                    robot.light(COLOURS[(k + n) % 4], 5)
                beat = first + (sum(beats[:n]) + 2 * k + 2) * one
                await asyncio.wait({task}, timeout=max(0.01, beat - time.monotonic()))
            print("part", n + 1, await task)
        robot.light("warm", 5)
        if show in FESTIVE:
            robot.light_effect("rainbow", speed=2)
        print("bow:", await robot.move({"pose": "droop", "seconds": 0.5, "hold": 0.8}))
        song.wait(10)
    finally:
        if song and song.poll() is None:
            song.kill()
        subprocess.run(["systemctl", "start", "lite-voice"])
        if not still:
            robot.still(False)
        robot.light(was.get("colour") or "warm", was.get("level") or 3)
        if show in FESTIVE and song and song.returncode == 0:  # over to the end: the rainbow stays a little, then its light from before
            robot.light_effect("rainbow", seconds=5, speed=2)
        await asyncio.sleep(0.5)
        bus.close()


async def dance_own():
    """The whole body, to its own song."""
    await show_of("own")


async def dance_529():
    """The 529 shake (529摇), the viral dance, with the whole body, to the short track; 16 s."""
    await show_of("529")


async def dance_xmas():
    """A Christmas dance, to We Wish You a Merry Christmas and Jingle Bells in 8-bit (xmas.py); 35 s."""
    await show_of("xmas")


async def dance_hips():
    """The back straight, hips and head against each other, harder; 35 s."""
    await show_of("hips")


async def main(name: str):
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)  # stopped half way: tidy up all the same
    await globals()["dance_" + name]()


if __name__ == "__main__":
    asyncio.run(main((sys.argv[1:] or ["own"])[0]))
