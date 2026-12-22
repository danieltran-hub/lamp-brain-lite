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
    "tilt": (1, 1, -110, 98, 50),  # at 85 the head fell behind past 60 degrees and the body dropped the move
    "turn": (2, 1, -105, 105, 70),  # + to the right of its picture
    "shoulder": (3, 1, -30, 24, 45),  # + up
    "elbow": (4, 1, -45, 70, 45),
}


WORDS = {"left": ("turn", -1), "right": ("turn", 1), "up": ("nod", 1), "down": ("nod", -1)}


def plain(pose):
    """{"left": 60} is {"turn": -60}: signs are easy to get wrong."""
    if not isinstance(pose, dict):
        return pose
    return {WORDS[k][0] if k in WORDS else k: float(v) * WORDS[k][1] if k in WORDS else v for k, v in pose.items()}


def frames(poses, hold: float = 0.3) -> list[list[int]]:
    if not poses:
        raise ValueError("move needs a pose, e.g. robot.move({'turn': 40, 'nod': 10})")
    at = dict.fromkeys(JOINTS, 0.0)
    out = [[0] * 5]
    for pose in [*map(plain, poses), dict.fromkeys(JOINTS, 0.0)]:
        if not isinstance(pose, dict) or set(pose) - set(JOINTS) - {"hold"}:
            raise ValueError(f"a pose is a dict of left, right, up, down, {', '.join(JOINTS)} in degrees (and hold in seconds), not {pose!r}")
        to = at | {k: max(JOINTS[k][2], min(JOINTS[k][3], float(v))) for k, v in pose.items() if k != "hold"}
        # eased in and out: the middle of a smooth step is 1.5 times its average speed
        need = max([1.5 * abs(to[k] - at[k]) / JOINTS[k][4] for k in JOINTS] + [0.3])
        steps = math.ceil(need * 1000 / STEP_MS)
        for i in range(1, steps + 1):
            k = i / steps
            k = k * k * (3 - 2 * k)
            out.append(_frame({j: at[j] + (to[j] - at[j]) * k for j in JOINTS}))
        still = max(0.0, min(8.0, float(pose.get("hold", hold))))
        out += [out[-1]] * round(still * 1000 / STEP_MS)
        at = to
    while out[-1] == out[-2] and len(out) > 16:  # no waiting at the end
        out.pop()
    out += [[0] * 5] * max(0, 16 - len(out))  # the body takes nothing under 1.5 s
    seconds = (len(out) - 1) * STEP_MS / 1000
    if seconds > LONGEST_S:
        raise ValueError(f"that move takes {seconds:.1f} s; one move is at most {LONGEST_S:.0f} s: fewer poses or shorter holds")
    return out


def _frame(degrees: dict) -> list[int]:
    out = [0] * 5
    for name, value in degrees.items():
        place, sign = JOINTS[name][:2]
        out[place] = round(sign * value * COUNTS)
    return out
