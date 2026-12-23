"""On the lamp: play postures one at a time, slowly, and compare where the joints went with where they should.
sudo python3 poses_test.py tall droop ...   (none: all of them)"""
import json, re, socket, sys, time
from pathlib import Path
sys.path.insert(0, "/opt/lite/brain")
import motion  # noqa: E402

BUS = Path("/run/pai-bus/body")
NAMES = ["base_yaw", "shoulder", "elbow", "head_roll", "head_pitch"]
PLACE = {"head_pitch": 0, "head_roll": 1, "base_yaw": 2, "shoulder": 3, "elbow": 4}


def joints():
    text = (BUS / "joint_states/latest").read_text()
    head, _, body = text.partition("\n")
    d = json.loads(body)
    return {n: (p * 180 / 3.14159265, c * 180 / 3.14159265) for n, p, c in zip(d["name"], d["position"], d["commanded"])}


def play(name, poses):
    frames = motion.frames(poses)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    s.sendto(json.dumps({"move": {"name": name, "step_ms": motion.STEP_MS, "frames": frames}, "source": "brain", "priority": "conversation"}).encode(),
             "/run/pai-body/mood.sock")
    s.close()
    t0, seen = time.time(), []
    while time.time() - t0 < (len(frames) - 1) * motion.STEP_MS / 1000 + 1.5:
        try:
            seen.append((time.time() - t0, joints()))
        except (OSError, ValueError):
            pass
        time.sleep(0.05)
    return seen


print("at rest", {n: round(p) for n, (p, _) in joints().items()})
play("poses-wake", [{"nod": 3, "hold": 6}])  # the arm rises first
time.sleep(6)  # it stands up first, and only then begins
stand = joints()
print("standing", {n: round(p) for n, (p, _) in stand.items()})
for posture in sys.argv[1:] or [p for p in [*motion.POSTURES, *motion.DANCES] if p != "stand"]:
    goal = max(motion.frames([{"pose": posture, "hold": 1}]), key=lambda f: sum(map(abs, f)))
    want = {n: goal[k] / motion.COUNTS for n, k in PLACE.items()}
    seen = play(f"poses-{posture}", [posture] if posture in motion.DANCES else [{"pose": posture, "seconds": 3, "hold": 1.5}])
    far = {n: max((s[1][n][0] - stand[n][0] for s in seen), key=abs) for n in want}
    lag = max(abs(s[1][n][0] - s[1][n][1]) for s in seen for n in want)
    off = max(abs(far[n] - want[n]) for n in want)
    print(f"{posture:8}", " ".join(f"{n} {far[n]:.0f}/{want[n]:.0f}" for n in want),
          f" off by {off:.0f}, behind by at most {lag:.0f} degrees", flush=True)
    time.sleep(0.7)
