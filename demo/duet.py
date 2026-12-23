"""A dance battle for two lamps side by side. One timeline, a part for each, counted from one start, which meet.py agrees on; each lamp keeps to it by its own clock.

  duet.py lead battle          invites the partner, then dances, with the music; 32 s; the song is not ours (battle.py)
  duet.py wait                 waits to be invited, again and again (lite-duet.service)
  duet.py dance START SHOW     the invited one's part; START by this lamp's own clock

Who the partner is and which side this lamp stands on, as you look at them, is in /var/lib/lite-brain/duet.json: {"partner": "lamp-75c9.local", "side": "left"}.
DUET_SIZE=0.3 makes every move smaller, for a first try. Leave two lamp-lengths between them: they lean towards each other."""

import array
import asyncio
import itertools
import json
import math
import os
import random
import signal
import socket
import subprocess
import sys
import threading
import wave
from pathlib import Path

import meet
from dance import LAG, motion

CONFIG = Path(os.environ.get("DUET_CONFIG", "/var/lib/lite-brain/duet.json"))
ME = os.environ.get("DUET_ME") or socket.gethostname() + ".local"
SIZE = float(os.environ.get("DUET_SIZE", "1"))
STEP_MS, RATE = 85, 24000
READY_S = 17.0  # from the invitation to the start of the music: 3 s to agree, 7 to get up from the folded rest, 3.4 to take their places

# shoulder, elbow, nod
UP, LOW, NEAR, NOSE, BACK, RISEN = (0, 0, 0), (4, -20, 6), (8, -14, 2), (15, -8, 2), (2, -14, 4), (12, 18, -8)
SINK = (-6, -20, 6)
DIP = (8, -22, -25)
HIP, LEANT, ABOVE, NOSES = (3, 8, -4), (-5, 29, -9), (13, 0, 4), (13, 2, 4)  # with room below for the dips
MELTED, TALL, HALF = (-20, -28, 12), (14, 39, -16), (9, 26, -11)  # of the 529
# A part: when, degrees turned to the partner, how much further the head turns to it, shape. It begins and ends standing, facing you, and is 1.5 to 10 s long (the body's limits).


RED, GREEN = (120, 0, 0), (0, 120, 10)
COLOURS = [RED, GREEN, (120, 75, 0), (0, 45, 130), (110, 0, 90), (0, 110, 110), (130, 35, 0), (60, 0, 130)]  # and gold, blue, pink, cyan, orange, violet


def restless(spans, seed) -> list:
    """Another colour at random every 1 to 2 seconds. Spans: from, to, how bright; a new one begins with a new colour."""
    chance, lights, was = random.Random(f"lamp {seed}"), [], None
    for at, to, bright in spans:
        while at < to:
            was = chance.choice([c for c in COLOURS if c != was])
            lights.append((at, tuple(round(v * bright) for v in was), None))
            at += chance.uniform(1, 2)
            if to - at < 0.5:  # not a colour for a blink
                break
    return lights


# The battle, to half a minute of a drill (battle.py), in its beats from the drop: -28 asleep, one wakes the other; 0 up on the drop, as one; 6 the left one shows off;
# 18 the right one's turn; 30 a truce, nose to nose; 42 the bow, while the beat falls away.
BATTLE_S = 60 / 147
BATTLE_AT = 0.1 + 28 * BATTLE_S


def battle(first: bool):
    shows = lambda b: [(b, 0, 0, UP), (b + 2.6, 0, 0, MELTED), (b + 3.2, 0, 0, MELTED), (b + 7.9, 0, 0, TALL), (b + 8.6, 0, 0, TALL), (b + 11.7, 0, 0, UP)]  # noqa: E731
    looks = lambda b: [(b, 0, 0, UP), (b + 3.2, 35, 10, LEANT), (b + 8, 35, 10, LEANT), (b + 11.7, 0, 0, UP)]  # noqa: E731
    waking = [(-23.6, 0, 0, DIP), (-20.6, 50, 14, NEAR), (-19.6, 50, 14, NEAR)] if first else [(-20.8, 0, 0, DIP), (-18.4, 0, 0, RISEN), (-18.1, 0, 0, RISEN)]
    parts = [
        [(-27.8, 0, 0, UP), (-25.2, 0, 0, DIP), *waking, (-16.2, 0, 0, UP)],
        [(-15.9, 0, 0, UP), (-13.2, 50, 12, NEAR), (-8.6, 50, 12, NEAR), (-5.3, 0, 0, UP)],
        [(-4.9, 0, 0, UP), (-2, 0, 0, SINK), (-1.8, 0, 0, SINK), (0.4, 0, 0, RISEN), (2.4, 0, 0, RISEN), (5.8, 0, 0, UP)],
        (shows if first else looks)(6.1), (looks if first else shows)(18.1),
        [(30.1, 0, 0, UP), (34, 42, 14, NOSES), (36, 42, 14, NOSES), (38, 42, 14, RISEN), (38.6, 42, 14, RISEN), (42, 0, 0, UP)],
        [(42.4, 0, 0, UP), (44.6, 22, 5, DIP), (47.2, 22, 5, DIP), (49.6, 0, 0, UP)]]
    return [[(BATTLE_AT + b * BATTLE_S, *rest) for b, *rest in part] for part in parts]


def limelight(first: bool):
    """Hardly lit while asleep; then the one who shows off is bright, the other dim."""
    awake, shows, looks = (-23.5, (6, 18), (18, 30)) if first else (-20, (18, 30), (6, 18))
    spans = sorted([(-28, awake, 0.12), (awake, 6, 1), (*shows, 1), (*looks, 0.12), (30, 42, 1)])
    return restless([(BATTLE_AT + a * BATTLE_S, BATTLE_AT + b * BATTLE_S, bright) for a, b, bright in spans], first) + [(BATTLE_AT + 42 * BATTLE_S, "rainbow", 5)]


# name: the song, when it has faded, each side's parts and lights
SHOWS = {"battle": ("private/battle.wav", BATTLE_AT + 50 * BATTLE_S, {"left": battle(True), "right": battle(False)}, {"left": limelight(True), "right": limelight(False)})}
# Shows with the 529 shake all through, small and quick: from which beat, how wide, how many beats a side
SHAKES = {"battle": {"at": BATTLE_AT, "beat": BATTLE_S, "plan": [(-28, 0, 1), (-16, 7, 1), (42, 0, 1)]}}


def _room(way, joint: str, most: float, swing: float, fastest: float, beat: float) -> list[float]:
    """How wide a swing may be at each moment: less where the joint is already moving quickly, none at the ends, and growing and shrinking gently."""
    step, near = STEP_MS / 1000, max(3, round(beat * 500 / STEP_MS))
    room = [min(most, max(0.0, fastest - abs(way[min(i + 1, len(way) - 1)][joint] - way[i][joint]) / step) / swing) for i in range(len(way))]
    for how in (min, lambda x: sum(x) / len(x)):
        room = [how(room[max(0, i - near):i + near + 1]) for i in range(len(room))]
    return [r * min(1, i * step / beat, (len(way) - 1 - i) * step / beat) for i, r in enumerate(room)]


def shake(way: list[dict], side: int, begins: float, beat: float, plan) -> None:
    """The 529 shake (dance.py), laid over the moves, and never quite still: hips from side to side, the head thrown almost twice as far against them, a dip
    on the beat. Begins: the beat this part begins on. Plan: from which beat, how wide, how many beats a side."""
    step, phase, wide = STEP_MS / 1000, 0.0, 0.0
    rooms = {beats: _room(way, "turn", 20, math.pi / (beats * beat), 78.0, beat) for beats in {p[2] for p in plan}}
    dips = _room(way, "elbow", 3, 2 * math.pi / beat, 60.0, beat)
    for i, pose in enumerate(way):
        now = begins + i * step / beat
        goal, beats = next((p[1:] for p in reversed(plan) if p[0] <= now), (0, plan[0][2]))
        swing = math.pi / (beats * beat)
        wide += max(-10 * step / beat, min(10 * step / beat, goal - wide))
        out = min(wide, rooms[beats][i])
        phase += swing * step
        head = min(1.9, 84 / (swing * max(out, 1)))  # as quick as it can follow
        pose["turn"] += out * math.sin(phase) * side
        pose["tilt"] -= out * math.sin(phase) * side * head
        down = dips[i] * math.cos(2 * math.pi * now) * min(1, wide / 7)
        pose["elbow"] += down
        pose["nod"] -= down / 2


def frames(part, side: str, size: float = 1.0, hips=None) -> list[list[int]]:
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
        out.append({"turn": way * turn, "tilt": way * tilt, "shoulder": arm[0], "elbow": arm[1], "nod": arm[2]})
    if hips:  # one of SHAKES
        shake(out, way, (part[0][0] - hips["at"]) / hips["beat"], hips["beat"], [(b, wide * size, beats) for b, wide, beats in hips["plan"]])
    return [[0] * 5, *map(motion._frame, out[1:]), [0] * 5]


def mixed(paths: list[Path]) -> bytes:
    """The song and what this lamp says, as one. Each file: one channel, 16 bits, RATE."""
    tracks = []
    for path in paths:
        with wave.open(str(path)) as w:
            assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, RATE), path
            tracks.append(array.array("h", w.readframes(w.getnframes())))
    if len(tracks) == 1:
        return tracks[0].tobytes()
    return array.array("h", (max(-32768, min(32767, sum(v))) for v in itertools.zip_longest(*tracks, fillvalue=0))).tobytes()


async def music(pcm: bytes, begins: float) -> subprocess.Popen:
    """Plays it so that it begins at that time: silence goes ahead of it, cut to length once the speaker really runs."""
    rate, wide = RATE, 2
    song = subprocess.Popen(["aplay", "-q", "-D", "device_speaker", "-t", "raw", "-f", "S16_LE", "-r", str(rate), "-c", "1", "--buffer-time=100000"],
                            stdin=subprocess.PIPE)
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


async def dance(show: str, side: str, start: float | None, partner: str | None = None):
    """start None: it leads, invites the partner, and brings the music."""
    from bus import Bus
    from robot import Robot
    leads, others = start is None, []
    if leads:
        start, how = await meet.invite(partner, show, patience=8)
        print("agreed:", how, flush=True)
        others = [how["at"]]
    song_of, faded, parts, lights = SHOWS[show]
    first = parts[side][0][0][0]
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
        here = Path(__file__).resolve().parent  # the one who leads plays the song; each says its own lines
        tracks = [here / song_of] * leads + [p for p in [(here / song_of).with_name(f"{show}-{side}.wav")] if p.exists()]
        staying = asyncio.ensure_future(stay(robot, start + first - LAG - 0.4))
        sound = await asyncio.to_thread(mixed, tracks) if tracks else b""
        await (await asyncio.create_subprocess_exec("systemctl", "stop", "lite-voice")).wait()
        await asyncio.sleep(max(0, start + first - 2 - meet.now()))
        if sound:
            song = await music(sound, start)
        shining = asyncio.ensure_future(shine(robot, lights[side], start))
        print("stood by:", await staying, flush=True)
        for n, part in enumerate(parts[side]):
            due = start + part[0][0] - LAG
            await asyncio.sleep(max(0, due - meet.now()))
            late = meet.now() - due
            print(f"part {n + 1} is {1000 * late:.1f} ms late", flush=True)
            if late > 0.1:  # better to join at the next part than to dance out of time
                continue
            print(await robot._act(f"brain-{5 + n % 4}", {"move": {"name": f"brain-{5 + n % 4}", "step_ms": STEP_MS, "frames": frames(part, side, SIZE, SHAKES[show])}}, all_of_it=True), flush=True)
        await stay(robot, start + faded)
        await shining
        if song:
            await asyncio.to_thread(song.wait, 10)
        others = []  # over to the end
    finally:
        if others:
            await meet.stop(others)
        if song and song.poll() is None:
            song.kill()
        subprocess.run(["systemctl", "start", "lite-voice"])
        if not still:
            robot.still(False)
        robot.light_effect("none")
        robot.light(was.get("colour") or "warm", was.get("level") or 3)
        await asyncio.sleep(0.5)
        bus.close()


async def stay(robot, until: float) -> str:
    """Stands and waits. Only a gesture keeps the lamp up: left alone for 90 s it folds, and getting up again takes 7. So: one too small to see."""
    said = "in time"
    while (left := until - meet.now()) >= 1.6:
        steps = int(min(9.9, left if left <= 9.9 else left / 2) * 10)
        said = await robot._act("brain-4", {"move": {"name": "brain-4", "step_ms": 100, "frames": [[0] * 5, *[[2, 0, 0, 0, 0]] * (steps - 1), [0] * 5]}}, all_of_it=True)
        if said != "over":
            await asyncio.sleep(0.2)
    return said


async def shine(robot, lights, start: float):
    for at, colour, level in lights:
        await asyncio.sleep(max(0, start + at - meet.now()))
        if colour == "rainbow":
            robot.light_effect("rainbow", speed=2)
        elif level is None:
            robot.light_pixels([colour])
        else:
            robot.light(colour, level)


def whoami(conf: dict) -> tuple[str, float, str]:
    """Its name, where it stands in a row, and whom it dances with."""
    return ME, float(conf.get("spot") or {"left": 1, "right": 9}.get(conf.get("side"), 5)), conf.get("troupe", "lite")


async def wait_for_it():
    while True:
        try:
            conf = json.loads(CONFIG.read_text())
            name, spot, troupe = whoami(conf)
            start, show, told = await meet.answer(conf.get("partner"), ready_in=READY_S, patience=600, me=name, spot=spot, troupe=troupe)
        except TimeoutError as e:
            if "confirm" in str(e):
                print(e, flush=True)
            continue
        except (OSError, ValueError, KeyError) as e:  # not set up yet, or no network, or the partner is off
            print("cannot listen for the partner yet:", repr(e), flush=True)
            await asyncio.sleep(3)
            continue
        if show not in SHOWS:
            print("invited to a dance it does not know:", show[:40], flush=True)
            continue
        print(f"invited to {show}; the music in %.2f s" % (start - meet.now()), flush=True)
        dancing = await asyncio.create_subprocess_exec(
            "systemd-run", "--quiet", "--collect", "--wait", "--pipe", "--unit=lite-dance", "--property=RuntimeMaxSec=150",
            "--property=ExecStopPost=/usr/bin/systemctl start lite-voice", f"--setenv=PAI_BUS_ROOT={os.environ.get('PAI_BUS_ROOT', '/run/pai-bus')}",
            f"--setenv=DUET_SIZE={SIZE}", sys.executable, __file__, "dance", repr(start), show)
        over, told_to_stop = asyncio.ensure_future(dancing.wait()), asyncio.ensure_future(meet.stopped(told["by"], me=name, spot=spot, troupe=troupe))
        await asyncio.wait({over, told_to_stop}, return_when=asyncio.FIRST_COMPLETED)
        if not over.done():
            print("the one who leads stopped", flush=True)
            await (await asyncio.create_subprocess_exec("systemctl", "stop", "lite-dance")).wait()
        told_to_stop.cancel()
        await asyncio.wait({told_to_stop})  # its port is free again
        print("danced" if not await over else "the dance broke off", flush=True)


async def main(what: str, *rest: str):
    if what == "wait":
        return await wait_for_it()
    asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    me, whole = json.loads(CONFIG.read_text()), asyncio.current_task()
    if os.environ.get("DUET_LEASH"):  # demo/run: when its connection ends, so does the dance
        loop = asyncio.get_running_loop()

        def leash():
            while os.read(0, 1000):  # not sys.stdin: Python cannot close it at the end while it is being read
                pass
            loop.call_soon_threadsafe(whole.cancel)
        threading.Thread(target=leash, daemon=True).start()
    try:
        if what == "dance":
            await dance(rest[1], me.get("side", "left"), float(rest[0]))
        else:
            await dance((*rest, "battle")[0], me.get("side", "left"), None, me.get("partner"))
    except (TimeoutError, OSError) as e:  # OSError: its name is not known on the network
        if what != "lead" or not isinstance(e, (TimeoutError, socket.gaierror)):
            raise
        print("no dance:", e, flush=True)
        sys.exit(3)


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
