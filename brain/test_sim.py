"""The simulated lamp still fits the lamp: its page, its gestures, its body."""

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CODE = """
import asyncio, json, os, shutil, sys
sys.path.insert(0, "sim")
import lamp
from robot import GESTURES
from bus import Bus, send_unix_dgram

async def go():
    bus = Bus("t")
    show, said = lamp.Show(), []
    body = lamp.Body(bus, show, lambda *a: None)
    body.tell = lambda name, state, why="": said.append((name, state))
    run = asyncio.ensure_future(body.run())
    ask = lambda **d: send_unix_dgram(os.environ["BODY_MOOD_SOCK"], d)
    ask(gesture="curious", priority="idle")
    await asyncio.sleep(0.1)
    ask(move={"name": "m", "step_ms": 20, "frames": [[0] * 5, [100] * 5, [0] * 5]}, priority="conversation")
    ask(gesture="cartwheel", priority="conversation")
    await asyncio.sleep(0.4)
    run.cancel()
    return said
panel = object.__new__(lamp.Panel)
out = {"page": lamp.Panel.page(panel).decode().count('id="stage"'), "missing": sorted(set(GESTURES) - set(lamp.clips())), "said": asyncio.run(go())}
shutil.rmtree(lamp.ROOT)
print(json.dumps(out))
"""


class SimTests(unittest.TestCase):
    def test_it_fits(self):
        p = subprocess.run([sys.executable, "-W", "ignore", "-c", CODE], cwd=REPO, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        out = json.loads(p.stdout)
        self.assertEqual(out["page"], 1)
        self.assertEqual(out["missing"], [])
        said = [tuple(x) for x in out["said"]]
        for x in (("curious", "interrupted"), ("m", "started"), ("cartwheel", "dropped"), ("m", "over")):
            self.assertIn(x, said)


if __name__ == "__main__":
    unittest.main()
