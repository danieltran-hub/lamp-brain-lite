"""Poses in degrees -> the keyframes the body takes: offsets from standing, in encoder counts,
[head pitch, head roll, base yaw, shoulder, elbow], beginning and ending at nothing.

The ranges are this lamp's servos' own; where the arm, the table or tipping over come sooner, the body's
reach map holds the pose, and a move that would tip the lamp is dropped whole.
"""

from __future__ import annotations

import math

COUNTS = 4096 / 360
STEP_MS = 100
LONGEST_S = 10.0  # the body's limit for one move
PICTURE = (66.8, 48.8)  # degrees from the middle of the camera picture to its right and bottom edge
JOINTS = {  # name: (place in a frame, sign, lowest and highest degrees, fastest degrees a second)
    "nod": (0, -1, -110, 28, 60),  # + up, - down
    "tilt": (1, 1, -110, 98, 60),  # the head turns on its neck, + to the right of its picture; at 85 the head fell behind past 60 degrees and the body dropped the move
    "turn": (2, 1, -105, 105, 70),  # + to the right of its picture
    "shoulder": (3, 1, -30, 24, 45),  # + up
    "elbow": (4, 1, -45, 70, 45),
}


# Whole-body shapes, each one read from across the room by its outline, as the lamp in Pixar's Luxo Jr. is.
# Chosen on lamp-ee17's reach map: safe from standing, from any one to any other, and turned to either side.
# Standing, its camera looks some 8 degrees down; the look is that + nod - shoulder + elbow.
POSTURES = {
    "tall": {"shoulder": 18, "elbow": 66, "nod": -37},  # stretched up, looking level: alert
    "proud": {"shoulder": 18, "elbow": 66, "nod": 5},  # stretched up, face to the sky
    "peek": {"shoulder": 18, "elbow": -6, "nod": 17},  # neck far out
    "peer": {"shoulder": 18, "elbow": -24, "nod": 14},  # leaning over, looking at the table
    "crouch": {"shoulder": -9, "elbow": -43, "nod": 17},  # folded low: about to spring, or hiding
    "small": {"shoulder": -30, "elbow": -30, "nod": 17},  # sunk back, looking up at someone bigger
    "droop": {"shoulder": 12, "elbow": -18, "nod": -25},  # head hanging
    "recoil": {"shoulder": -6, "elbow": 54, "nod": -62},  # drawn back and away
    "stand": {"shoulder": 0, "elbow": 0, "nod": 0},
    # side-on, the head turned back over the shoulder to where it was looking
    "aside_left": {"shoulder": 0, "elbow": 10, "nod": 5, "turn": -78, "tilt": 78},
    "aside_right": {"shoulder": 0, "elbow": 10, "nod": 5, "turn": 78, "tilt": -78},
}
# What it does on its way to a pose and while it stays there, any of them together: joint, degrees, swings a beat.
RHYTHMS = {
    "hips": [("turn", 18, 1), ("tilt", -18, 1)],  # the base swings, the head turns against it: the face stays
    "head": [("tilt", -18, 1)],  # with the hips it goes further, to their other side
    "nod": [("nod", 7, 2)],
    "bounce": [("elbow", 9, 1), ("shoulder", 2, 1)],  # the shoulder keeps the balance: else it tips when drawn back
    "sway": [("turn", 14, 0.5), ("nod", 5, 0.5)],
}
ALSO = {"shimmy": ["hips", "head"], "dance": ["hips", "bounce"], "shake": ["head"], "headshake": ["head"], "wiggle": ["hips"]}  # what the model also calls them
BEAT_S = 1.6
SWIFTEST = {"nod": 62, "tilt": 80, "turn": 74, "shoulder": 50, "elbow": 56}  # travel and rhythm together, degrees a second
# The head right above the base, the elbow far behind it: only the hips go.
_LOW = {"shoulder": -28, "elbow": -40, "nod": 17, "turn": 0, "tilt": 0}
DANCES = {"hips": _LOW | {"with": "hips", "hold": 4.5}, "shimmy": _LOW | {"with": ["hips", "head"], "hold": 4.5}}
# How each mood of life/state shows in its own time: these poses, with these rhythms. The speed comes from the energy (pace).
MOODS = {
    ("lively", "curious"): (("peek", "tall", "crouch", "aside_left", "aside_right"), ("head", "bounce")),
    ("lively", "content"): (("tall", "proud", "hips", "shimmy", "crouch"), ("hips", "bounce")),
    ("calm", "curious"): (("peek", "peer", "aside_left", "aside_right"), ("nod", "head")),
    ("calm", "content"): (("stand", "proud", "tall", "peer"), ("sway", "nod")),
    ("low on energy", "curious"): (("peer", "small", "stand"), ("nod",)),
    ("low on energy", "content"): (("stand", "droop", "small"), ("sway",)),
    "sleepy": (("droop", "small", "crouch"), ("sway",)),
}
FEELINGS = {"surprised": "recoil", "scared": "recoil", "sad": "droop", "sleepy": "droop", "shy": "small", "curious": "peek",
            "happy": "tall", "excited": "tall", "stretching": "proud", "stretch": "proud", "standing": "stand"}  # what the model also calls them
WORDS = {"left": ("turn", -1), "right": ("turn", 1), "up": ("nod", 1), "down": ("nod", -1), "head_pitch": ("nod", 1), "head_roll": ("tilt", 1), "base_yaw": ("turn", 1),
         "head_left": ("tilt", -1), "head_right": ("tilt", 1)}


def of_mood(mood: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """"lively, content" -> its poses and its rhythms; sleepy goes before the rest."""
    words = [w.strip() for w in str(mood or "").split(",")]
    return MOODS["sleepy"] if "sleepy" in words else MOODS.get(tuple(words[:2]), MOODS["calm", "content"])


def pace(energy: float, sleepy: float = 0.0) -> float:
    """How fast it moves in its own time: 0.5 worn out, 1 as asked, 1.3 full of energy."""
    return 0.5 + 0.8 * max(0.0, min(1.0, energy - 0.4 * sleepy))


def plain(pose):
    """{"left": 60} is {"turn": -60}: signs are easy to get wrong. "tall" is that posture; {"pose": "tall", "down": 10} starts from it."""
    if isinstance(pose, str):
        pose = {"pose": pose}
    if not isinstance(pose, dict):
        return pose
    if "pose" in pose:
        pose = pose | {"pose": FEELINGS.get(pose["pose"], pose["pose"])}
        if pose["pose"] in DANCES:
            return DANCES[pose["pose"]] | plain({k: v for k, v in pose.items() if k != "pose"})
        if pose["pose"] not in POSTURES:
            raise ValueError(f"no posture {pose['pose']!r}; have: {', '.join([*POSTURES, *DANCES])}")
        own = plain({k: v for k, v in pose.items() if k != "pose"})
        shape = {"turn": 0, "tilt": 0} | POSTURES[pose["pose"]]  # the whole outline: it faces ahead unless told
        for joint in set(shape) & set(own):  # what is added to a posture bends it, not undoes it
            own[joint] += shape[joint]
        return shape | own
    return {WORDS[k][0] if k in WORDS else k: float(v) * WORDS[k][1] if k in WORDS else v for k, v in pose.items()}


def _rhythms(asked) -> dict[str, float]:
    """"hips", ["hips", "head"] or {"hips": 0.5}: name -> how strongly."""
    asked = {asked: 1} if isinstance(asked, str) else asked if isinstance(asked, dict) else dict.fromkeys(asked or [], 1)
    out = {}
    for name, much in asked.items():
        for one in ALSO.get(name, [name if name in RHYTHMS else "sway"]):  # a word it made up is not worth losing the move for
            out[one] = max(0.0, min(1.5, float(much)))
    return out


class TooLong(ValueError):
    pass


def frames(poses, hold: float = 0.3, pace: float = 1.0) -> list[list[int]]:
    """Too long as asked: the holds, and what should go slowly, are shortened until it fits."""
    if len(poses) == 1 and isinstance(poses[0], (list, tuple)):  # move([a, b]) is move(a, b)
        poses = poses[0]
    poses, short = [plain(p) for p in poses], 1.0
    while True:
        out = _frames(poses, hold, short, pace)
        seconds = (len(out) - 1) * STEP_MS / 1000
        if seconds <= LONGEST_S:
            return out
        if short <= 0 and pace < 1 and len(poses) == 1:
            pace = min(1.0, pace + 0.1)  # one pose cannot be split: too tired for it, it hurries a little
            continue
        if short <= 0:
            raise TooLong(f"that move takes {seconds:.1f} s at its fastest; one move is at most {LONGEST_S:.0f} s: fewer poses, "
                             "or a second move after `await`ing the first")
        short = round(short - 0.1, 1)


def parts(poses, hold: float = 0.3, pace: float = 1.0) -> list[list[list[int]]]:
    """The frames of as few moves as the poses need, played one after the other: the body takes 10 s in one."""
    out, rest = [], list(poses)
    while True:
        for n in range(len(rest), 0, -1):
            try:
                out.append(frames(rest[:n], hold, pace))
                break
            except TooLong:
                if n == 1:
                    raise
        else:
            return out + ([] if out else [frames(rest, hold)])  # no pose at all: says so
        rest = rest[n:]
        if not rest:
            return out


def _frames(poses, hold: float, short: float, pace: float = 1.0) -> list[list[int]]:
    if not poses:
        raise ValueError("move needs a pose, e.g. robot.move({'turn': 40, 'nod': 10})")
    at = dict.fromkeys(JOINTS, 0.0)
    way, doing, beats = [at], [{}], [BEAT_S]  # for each frame: where the pose is, what is done with it, how fast
    for pose in [*poses, dict.fromkeys(JOINTS, 0.0)]:
        if not isinstance(pose, dict) or set(pose) - set(JOINTS) - {"hold", "seconds", "with", "beat"}:
            raise ValueError(f"a pose is a dict of left, right, up, down, {', '.join(JOINTS)} in degrees (and hold, seconds, or a posture: {', '.join(POSTURES)}), not {pose!r}")
        to = at | {k: max(JOINTS[k][2], min(JOINTS[k][3], float(v))) for k, v in pose.items() if k in JOINTS}
        # eased in and out: the middle of a smooth step is 1.5 times its average speed
        need = max([1.5 * abs(to[k] - at[k]) / (80 if k == "tilt" and abs(to[k] - at[k]) <= 60 else JOINTS[k][4]) / min(1.0, pace) for k in JOINTS]
                   + [0.3, min(5.0, float(pose.get("seconds", 0))) * short / pace])  # never faster than the joints can
        does, beat = _rhythms(pose.get("with")), max(1.0, min(5.0, float(pose.get("beat", BEAT_S)) / pace))
        steps = math.ceil(need * (1.5 if does else 1) * 1000 / STEP_MS)  # with a rhythm on top the joints need room
        for i in range(1, steps + 1):
            k = i / steps
            k = k * k * (3 - 2 * k)
            way.append({j: at[j] + (to[j] - at[j]) * k for j in JOINTS})
        still = max(0.0, min(8.0, float(pose.get("hold", 3 if does else hold)))) * short / pace
        way += [to] * round(still * 1000 / STEP_MS)
        doing += [does] * (len(way) - len(doing))
        beats += [beat] * (len(way) - len(beats))
        at = to
    out = [_frame(pose) for pose in _blended(way, doing, beats)]
    while out[-1] == out[-2] and len(out) > 16:  # no waiting at the end
        out.pop()
    out += [[0] * 5] * max(0, 16 - len(out))  # the body takes nothing under 1.5 s
    return out


def _blended(way: list[dict], doing: list[dict], beats: list[float]) -> list[dict]:
    """The rhythms laid over the way from pose to pose: each swells and fades within half a second and keeps its beat from one
    pose to the next. Where both together would be too fast for a joint, the swings get smaller."""
    if not any(doing):
        return way
    over, much, phase = [], dict.fromkeys(RHYTHMS, 0.0), 0.0
    for i, (does, beat) in enumerate(zip(doing, beats)):
        left = (len(way) - 1 - i) * 0.2  # all is quiet at the end
        phase += 2 * math.pi * STEP_MS / 1000 / beat
        add = dict.fromkeys(JOINTS, 0.0)
        for name, parts_ in RHYTHMS.items():
            want = does.get(name, 0.0)
            much[name] = min(left, much[name] + max(-0.2, min(0.2, want - much[name]))) if i else 0.0
            for joint, degrees, swings in parts_:
                add[joint] += much[name] * degrees * math.sin(phase * swings)
        over.append(add)
    size = 1.0
    while True:
        out = [{j: max(JOINTS[j][2], min(JOINTS[j][3], pose[j] + size * add[j])) for j in JOINTS} for pose, add in zip(way, over)]
        if size <= 0 or all(abs(b[j] - a[j]) * 1000 / STEP_MS <= SWIFTEST[j] for a, b in zip(out, out[1:]) for j in JOINTS):
            return out
        size = round(size - 0.05, 2)


def _frame(degrees: dict) -> list[int]:
    out = [0] * 5
    for name, value in degrees.items():
        place, sign = JOINTS[name][:2]
        out[place] = round(sign * value * COUNTS)
    return out
