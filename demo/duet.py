"""A dance for two lamps side by side, after the reel of two small lamps (instagram DgCylpDIgla): they look at each other, turn to you, turn back,
lean in till they are nose to nose and glow purple, draw back and rise; one leans over the other, who leans back; one bows, the other bows back, and both turn to you, tall. One
timeline in the reel's own seconds, two parts, counted from one start, which meet.py agrees on; each lamp keeps to it by its own clock.

  duet.py lead                 invites the partner, then dances, with the music
  duet.py wait                 waits to be invited, again and again (lite-duet.service)
  duet.py dance START          the invited one's part; START by this lamp's own clock

Who the partner is and which side this lamp stands on, as you look at them, is in /var/lib/lite-brain/duet.json: {"partner": "lamp-75c9.local",
"side": "left"}. The reel's sound is not ours: private/duet.wav, on the lamp only; without it, dance.wav. DUET_SIZE=0.3 makes every move smaller,
for a first try. Leave two lamp-lengths between them: they lean towards each other."""

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import wave
from pathlib import Path

import meet
from dance import LAG, motion

CONFIG = Path(os.environ.get("DUET_CONFIG", "/var/lib/lite-brain/duet.json"))
SIZE = float(os.environ.get("DUET_SIZE", "1"))
STEP_MS = 85
READY_S = 15.5  # from the invitation to the start of the music: 3 s to agree, 7 to get up from the folded rest, 1.7 of dance before it

# shoulder, elbow, nod
UP, RISEN, NEAR, NOSE, BACK = (0, 0, 0), (12, 22, -10), (8, -4, 4), (15, -7, 2), (-6, -10, 8)
BOW, DEEP, TALL = (8, -12, -22), (10, -18, -30), (12, 38, -22)
OVER, AWAY = (15, -12, 4), (-8, 32, -20)  # one leans over the other, who leans back and looks up: the head 7 cm forward, 9 cm back
# Seconds into the reel, degrees turned to the partner, how much further the head turns to it, shape. Each part begins and ends standing, facing you,
# and is 10 s at most (the body's limit), so the turn to each other that the reel opens in comes before its first second.
OPENING = [(-1.7, 0, 0, UP), (-0.4, 60, 18, UP), (0.0, 60, 18, UP), (1.1, 0, 0, (4, 12, -6)), (1.6, 0, 0, UP)]
LEFT = [(1.7, 0, 0, UP), (2.8, 60, 14, NEAR), (3.5, 60, 18, NOSE), (3.95, 60, 10, NOSE), (4.6, 60, 18, BACK), (5.3, 60, 16, RISEN), (6.1, 60, 18, OVER),
        (6.6, 60, 10, OVER), (7.2, 60, 18, OVER), (7.8, 60, 18, UP), (8.15, 60, 18, UP), (8.55, 60, 18, BOW), (9.0, 60, 18, UP), (10.2, 60, 18, UP), (11.5, 0, 0, UP)]
RIGHT = [(1.7, 0, 0, UP), (2.8, 60, 14, NEAR), (3.5, 60, 18, NOSE), (3.95, 60, 24, NOSE), (4.6, 60, 18, BACK), (5.3, 60, 16, RISEN), (6.1, 60, 18, AWAY),
         (6.6, 60, 26, AWAY), (7.2, 60, 18, AWAY), (8.1, 60, 18, UP), (8.95, 60, 18, UP), (9.5, 60, 18, DEEP), (9.65, 60, 18, DEEP), (10.2, 60, 18, UP), (11.5, 0, 0, UP)]
ENDING = [(11.6, 0, 0, UP), (12.6, 0, 0, TALL), (13.3, 0, 0, TALL), (14.1, 0, 0, UP)]
PARTS = {"left": [OPENING, LEFT, ENDING], "right": [OPENING, RIGHT, ENDING]}
FIRST = OPENING[0][0]
# seconds, colour, level
LIGHTS = {"left": [(-1.7, "white", 4), (2.2, "pink", 5), (2.6, "white", 4), (3.6, "purple", 2), (4.2, "purple", 3), (4.9, "purple", 5), (7.3, "white", 4)],
          "right": [(-1.7, "white", 4), (3.9, "purple", 2), (4.5, "purple", 3), (5.2, "purple", 5), (7.3, "white", 4), (9.5, "pink", 4), (10.4, "white", 4)]}


def frames(part, side: str, size: float = 1.0) -> list[list[int]]:
    """From one time to the next at an even speed with soft ends."""
    way, out = -1 if side == "left" else 1, []  # the one on the left has its partner at its own left
    for n in range(round((part[-1][0] - part[0][0]) * 1000 / STEP_MS)):
        at = part[0][0] + n * STEP_MS / 1000
        (a, *was), (b, *to) = next(((p, q) for p, q in zip(part, part[1:]) if at < q[0]), part[-2:])
        t, soft = min(1, (at - a) / (b - a)), 0.25
        k = min(t, 1 - t)
        k = k * k / (2 * soft * (1 - soft)) if k < soft else (k - soft / 2) / (1 - soft)
        k = k if t <= 0.5 else 1 - k
        turn, tilt, *arm = ((p + (q - p) * k) * size for p, q in zip((*was[:2], *was[2]), (*to[:2], *to[2])))
        out.append(motion._frame({"turn": way * turn, "tilt": way * tilt, "shoulder": arm[0], "elbow": arm[1], "nod": arm[2]}))
    return out + [[0] * 5]


async def music(path: Path, begins: float) -> subprocess.Popen:
    """The song so that it begins at that time: silence goes ahead of it, cut to length once the speaker really runs."""
    with wave.open(str(path)) as w:
        rate, wide, pcm = w.getframerate(), w.getnchannels() * w.getsampwidth(), w.readframes(w.getnframes())
        song = subprocess.Popen(["aplay", "-q", "-D", "device_speaker", "-t", "raw", "-f", "S16_LE", "-r", str(rate), "-c", str(w.getnchannels()),
                                 "--buffer-time=100000"], stdin=subprocess.PIPE)
    ahead = 0.4
    song.stdin.write(bytes(int(ahead * rate) * wide))
    song.stdin.flush()
    status = Path("/proc/asound/device_cmedia/pcm0p/sub0/status")
    for _ in range(400):
        if "RUNNING" in status.read_text():
            break
        if song.poll() is not None:
            raise RuntimeError("the speaker is taken")
        await asyncio.sleep(0.002)
    rest = begins - meet.now() - ahead
    if rest < 0:  # late: begin inside the song, still in time
        pcm = pcm[int(-rest * rate) * wide:]

    def feed():
        try:
            song.stdin.write(bytes(int(max(0, rest) * rate) * wide) + pcm)
            song.stdin.close()
        except BrokenPipeError:
            pass
    asyncio.get_running_loop().run_in_executor(None, feed)
    return song


async def dance(side: str, start: float | None, partner: str | None = None):
    """start None: it leads, invites the partner and brings the music."""
    from bus import Bus
    from robot import Robot
    leads = start is None
    if leads:
        start, how = await meet.invite(partner, "duet", patience=8)
        print("agreed:", how, flush=True)
    bus = Bus("dancer")
    robot = Robot(bus, lambda *a: print(*a))
    robot.ends.listen("body/gesture")
    still, was = (robot.sense("life/state") or {}).get("still"), robot.sense("light/state") or {}
    song = None
    try:
        await asyncio.sleep(0.5)
        robot.still(True)  # no ideas of its own in the middle
        while start - meet.now() > 5:  # until what it is playing now is over
            if (up := await robot.move({"nod": 3, "hold": 0.5})) == "over":
                break
            await asyncio.sleep(0.5)
        print("getting up:", up, flush=True)
        await (await asyncio.create_subprocess_exec("systemctl", "stop", "lite-voice")).wait()
        await asyncio.sleep(max(0, start + FIRST - 1 - meet.now()))
        if leads:
            here = Path(__file__).resolve().parent
            song = await music(next(p for p in (here / "private/duet.wav", here / "dance.wav") if p.exists()), start)
        lights = asyncio.ensure_future(shine(robot, side, start))
        for n, part in enumerate(PARTS[side]):
            due = start + part[0][0] - LAG
            await asyncio.sleep(max(0, due - meet.now()))
            late = meet.now() - due
            print(f"part {n + 1} is {1000 * late:.1f} ms late", flush=True)
            if late > 0.1:  # better to join at the next part than to dance out of time
                continue
            print(await robot._act(f"brain-{5 + n}", {"move": {"name": f"brain-{5 + n}", "step_ms": STEP_MS, "frames": frames(part, side, SIZE)}}, all_of_it=True), flush=True)
        await lights
        if song:
            await asyncio.to_thread(song.wait, 10)
    finally:
        if song and song.poll() is None:
            song.kill()
        subprocess.run(["systemctl", "start", "lite-voice"])
        if not still:
            robot.still(False)
        robot.light_effect("none")
        robot.light(was.get("colour") or "warm", was.get("level") or 3)
        await asyncio.sleep(0.5)
        bus.close()


async def shine(robot, side: str, start: float):
    for at, colour, level in LIGHTS[side]:
        await asyncio.sleep(max(0, start + at - meet.now()))
        robot.light(colour, level)


async def wait_for_it():
    while True:
        try:
            start, _ = await meet.answer(json.loads(CONFIG.read_text())["partner"], ready_in=READY_S, patience=600)
        except TimeoutError as e:
            if "confirm" in str(e):
                print(e, flush=True)
            continue
        except (OSError, ValueError, KeyError) as e:  # not set up yet, or no network, or the partner is off
            print("cannot listen for the partner yet:", repr(e), flush=True)
            await asyncio.sleep(3)
            continue
        print("invited; the music in %.2f s" % (start - meet.now()), flush=True)
        show = await asyncio.create_subprocess_exec(
            "systemd-run", "--quiet", "--collect", "--wait", "--pipe", "--unit=lite-dance", "--property=RuntimeMaxSec=90",
            "--property=ExecStopPost=/usr/bin/systemctl start lite-voice", f"--setenv=PAI_BUS_ROOT={os.environ.get('PAI_BUS_ROOT', '/run/pai-bus')}",
            f"--setenv=DUET_SIZE={SIZE}", sys.executable, __file__, "dance", repr(start))
        print("danced" if not await show.wait() else "the dance broke off", flush=True)


async def main(what: str, *rest: str):
    if what == "wait":
        return await wait_for_it()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    me = json.loads(CONFIG.read_text())
    try:
        await dance(me["side"], float(rest[0]) if what == "dance" else None, me["partner"])
    except (TimeoutError, OSError) as e:  # OSError: its name is not known on the network
        if what != "lead" or not isinstance(e, (TimeoutError, socket.gaierror)):
            raise
        print("no dance:", e, flush=True)
        sys.exit(3)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
