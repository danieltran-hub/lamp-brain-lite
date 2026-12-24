#!/usr/bin/env python3
"""Whether the body will take a move, before a lamp is asked to do it. Run from the repository.

  check.py 529 | battle                                     a show, on both lamps
  check.py '[{"pose": "crouch", "with": "bounce"}, "tall"]'    what robot.move would be given
  check.py frames.json                                      {"step_ms": 85, "frames": [[pitch, roll, yaw, shoulder, elbow], ...]}, or a list of those

Speed, length, reach map with 2 degrees to spare (the body adds some of its own), how far a joint falls behind, tipping. BAD: the body refuses it. TRY: an estimate says it may be
dropped half way; it is on the strict side (the 529 gets it, and is danced to the end), so the lamp decides."""
import json
import math
import sys
from pathlib import Path

ROOT = next((p for p in [Path.cwd(), *Path(__file__).resolve().parents] if (p / "brain/motion.py").exists()), None) or sys.exit("run it inside lamp-brain-lite")
sys.path[:0] = [str(ROOT / "demo"), str(ROOT / "brain")]
import motion  # noqa: E402

NAMES = ("nod", "tilt", "turn", "shoulder", "elbow")
FASTEST, TIP_MM = (900, 1300, 1000, 800, 800), 22  # os/crates/body/src/moves.rs; and where a real lamp began to be refused
STAND = {"ee17": (1772, 2004, 2008, 2639, 2585), "75c9": (1794, 2059, 2012, 2639, 2570)}  # counts, standing; measured 2026-12-23
MASSES = ROOT / "ref/physical-ai/os/deploy/lamp-4ace/lean-first-software.json"  # not in this repository: without it tipping is not checked


def off_the_map(lamp, frames):
    m = json.loads((ROOT / f"deploy/reach/lamp-{lamp}.json").read_text())
    axes, turn, shift = m["axes"], m["turn"], m["frame"]["offset"]
    near = lambda ax, v: min(range(len(ax)), key=lambda i: abs(ax[i] - v))  # noqa: E731
    around = lambda ax, v: {max([i for i, a in enumerate(ax) if a <= v] or [0]), min([i for i, a in enumerate(ax) if a >= v] or [len(ax) - 1])}  # noqa: E731
    inside = lambda runs, v: any(a <= v <= b for a, b in runs)  # noqa: E731
    bad = {}
    for n, frame in enumerate(frames):
        pitch, roll, yaw, shoulder, elbow = (s + v for s, v in zip(STAND[lamp], frame))
        pitch, shoulder, elbow = pitch - shift["pitch"], shoulder - shift["shoulder"], elbow - shift["elbow"]
        i, j, k = near(turn["axes"]["shoulder"], shoulder), near(turn["axes"]["elbow"], elbow), near(turn["axes"]["pitch"], pitch)
        if not all(inside(m["safe_pitch_runs"][a][b], pitch) for a in around(axes["shoulder"], shoulder) for b in around(axes["elbow"], elbow)):
            bad.setdefault("arm", n)
        if not inside(turn["safe_yaw_runs"][i][j][k], yaw):
            bad.setdefault("turn", n)
        if not inside(turn["safe_roll_runs"][i][j][k], roll):
            bad.setdefault("tilt", n)
    return bad


def behind(degrees, step_ms):
    """Seconds a joint is more than 13 degrees behind (at 0.2 the body drops the move), and the most. The lag was fitted to a real head."""
    dt, late, tau, most = 0.005, 0.08, 0.10, 200
    goal = []
    for i in range(int((len(degrees) - 1) * step_ms / 1000 / dt) + 80):
        q = min(i * dt * 1000 / step_ms, len(degrees) - 1.0001)
        goal.append(degrees[int(q)] + (degrees[int(q) + 1] - degrees[int(q)]) * (q - int(q)))
    at, run, longest, far = goal[0], 0, 0, 0
    for i, g in enumerate(goal):
        at += max(-most, min(most, (goal[max(0, i - round(late / dt))] - at) / tau)) * dt
        run = run + 1 if abs(g - at) > 13 else 0
        longest, far = max(longest, run), max(far, abs(g - at))
    return longest * dt, far


def tipping():
    if not MASSES.exists():
        return None
    g = json.loads(MASSES.read_text())
    mul = lambda A, B: [[sum(A[i][k] * B[k][j] for k in range(3)) for j in range(3)] for i in range(3)]  # noqa: E731
    on = lambda A, v: [sum(A[i][k] * v[k] for k in range(3)) for i in range(3)]  # noqa: E731

    def about(axis, angle):
        n = math.sqrt(sum(v * v for v in axis))
        x, y, z = (v / n for v in axis)
        c, s = math.cos(angle), math.sin(angle)
        k = 1 - c
        return [[c + x * x * k, x * y * k - z * s, x * z * k + y * s], [y * x * k + z * s, c + y * y * k, y * z * k - x * s], [z * x * k - y * s, z * y * k + x * s, c + z * z * k]]
    place = {"base_yaw": 2, "shoulder": 3, "elbow": 4, "head_roll": 1, "head_pitch": 0}
    links = [(place[p["joint"]], p["origin_m"], mul(mul(about([0, 0, 1], p["rpy_rad"][2]), about([0, 1, 0], p["rpy_rad"][1])), about([1, 0, 0], p["rpy_rad"][0])),
              p["axis"], p["angle_zero_rad"], p["mass_kg"], p["com_m"]) for p in g["links"]]
    base = g["base"]
    whole = base["mass_kg"] + sum(p[5] for p in links)

    def off(frame):
        R, at, M = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, 0, 0], [v * base["mass_kg"] for v in base["com_m"]]
        for j, origin, fixed, axis, zero, mass, com in links:
            at = [p + q for p, q in zip(at, on(R, origin))]
            R = mul(mul(R, fixed), about(axis, (STAND["ee17"][j] + frame[j] - 2048) * 2 * math.pi / 4096 - zero))
            M = [p + (q + s) * mass for p, q, s in zip(M, at, on(R, com))]
        return math.hypot(M[0], M[1]) / whole * 1000
    return off


def judge(name, frames, step_ms, lamps, off) -> bool:
    wrong, seconds = [], (len(frames) - 1) * step_ms / 1000
    if frames[0] != [0] * 5 or frames[-1] != [0] * 5:
        wrong.append("does not begin and end standing")
    if not 1.5 <= seconds <= 10:
        wrong.append(f"lasts {seconds:.2f} s, not 1.5 to 10")
    speed = [max(abs(b[j] - a[j]) for a, b in zip(frames, frames[1:])) * 1000 / step_ms for j in range(5)]
    wrong += [f"{n} too fast: {v:.0f} of {most} counts/s" for n, v, most in zip(NAMES, speed, FASTEST) if v >= most]
    late = [behind([f[j] / motion.COUNTS for f in frames], step_ms) for j in range(3)]
    maybe = [f"{n} may fall more than 13 degrees behind for {s:.2f} s, and the body drops a move at 0.2: try this one first" for n, (s, _) in zip(NAMES, late) if s >= 0.15]
    for lamp in lamps:
        wrong += [f"{lamp}: {what} off the reach map from frame {n}" for what, n in off_the_map(lamp, frames).items()]
        if not wrong:
            for p, q in ((23, 0), (-23, 0), (0, 23), (0, -23)):
                if off_the_map(lamp, [[*f[:3], f[3] + p, f[4] + q] for f in frames[4:-4]]):
                    wrong.append(f"{lamp}: less than 2 degrees from the edge of the reach map")
                    break
    tip = max(map(off, frames)) if off else None
    if tip and tip >= TIP_MM:
        wrong.append(f"tips: {tip:.1f} mm, {TIP_MM} at most")
    print("BAD" if wrong else "TRY" if maybe else "OK ", f"{name}: {seconds:.2f} s, speed", "/".join(f"{v:.0f}" for v in speed),
          f"counts/s, furthest behind {max(f for _, f in late):.0f} degrees,", f"tip {tip:.1f} mm" if off else "tip NOT CHECKED", *(f"\n     {w}" for w in wrong + maybe))
    return not wrong


def moves(what):
    """name, frames, step_ms, lamps"""
    if what == "529":
        import dance
        return [(f"529 part {n + 1}", dance.frames(p, b), dance.STEP_MS, STAND) for n, (p, b) in enumerate(zip(dance.PARTS, dance.BEATS))]
    if what.endswith(".json"):
        made = json.loads(Path(what).read_text())
        return [(f"move {n + 1}", m["frames"], m["step_ms"], STAND) for n, m in enumerate(made if isinstance(made, list) else [made])]
    if what[:1] in "[{\"":
        poses = json.loads(what)
        return [(f"move {n + 1}", f, motion.STEP_MS, STAND) for n, f in enumerate(motion.parts(poses if isinstance(poses, list) else [poses]))]
    import duet
    if what not in duet.SHOWS:
        sys.exit(f"no show {what!r}; have: 529, {', '.join(duet.SHOWS)}")
    return [(f"{what} {side} part {n + 1}, standing {stands}", duet.frames(p, stands, 1, duet.SHAKES.get(what)), duet.STEP_MS, STAND)
            for side, parts in duet.SHOWS[what][2].items() for stands in ("left", "right") for n, p in enumerate(parts)]


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    off = tipping()
    good = [judge(name, f, step, lamps, off) for name, f, step, lamps in moves(sys.argv[1])]
    print("NOTHING BAD" if all(good) else "NOT OK", "" if off else f"(but tipping was not checked: no {MASSES.relative_to(ROOT)})")
    sys.exit(not all(good))
