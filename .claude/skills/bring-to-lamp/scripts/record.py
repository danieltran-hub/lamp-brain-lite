"""On the lamp, while it moves: where the joints were and where they should have been.

  scripts/lamp --sync .claude/skills/bring-to-lamp/scripts/record.py
  scripts/lamp 'sudo -n python3 lamp-brain-lite/record.py 40' > /tmp/joints.json      40 seconds; a summary goes to stderr"""
import json
import math
import sys
import time
from pathlib import Path

latest, rows, last, names = Path("/run/pai-bus/body/joint_states/latest"), [], None, []
end = time.monotonic() + float(sys.argv[1])
while time.monotonic() < end:
    try:
        d = json.loads(latest.read_text().partition("\n")[2])
    except (OSError, ValueError):
        time.sleep(0.008)
        continue
    if d["position"] != last:
        last, names = d["position"], d["name"]
        rows.append([time.clock_gettime(time.CLOCK_MONOTONIC_RAW), *(round(math.degrees(v), 2) for v in [*last, *d["commanded"]])])
    time.sleep(0.008)
print(json.dumps({"names": names, "rows": rows}))
for j, name in enumerate(names):
    did, told = [r[1 + j] for r in rows], [r[1 + len(names) + j] for r in rows]
    print(f"{name}: moved over {max(did) - min(did):.0f} degrees, at most {max(abs(a - b) for a, b in zip(did, told)):.0f} behind", file=sys.stderr)
