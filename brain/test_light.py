"""Tests for the light effects, as asked by the brain and as drawn."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
sys.path[:0] = [str(HERE), str(HERE.parent / "io")]
os.environ.setdefault("PAI_BUS_ROOT", tempfile.mkdtemp(prefix="lbp", dir="/tmp"))
os.environ["RING_DEVICE"] = "/nonexistent"
import light_io  # noqa: E402
from bus import Bus  # noqa: E402
from robot import EFFECTS, Robot  # noqa: E402


class LightTests(unittest.TestCase):
    def setUp(self):
        self.io = light_io.LightIO()

    def drawn(self, t=1.0, **effect):
        self.io.on_effect(effect)
        self.io.effect and self.io.effect.update(until=1e18)
        return self.io.frame(t)

    def test_a_spinning_rainbow_has_many_colours_and_turns(self):
        a = self.drawn(effect="spin", colour="rainbow", speed=0.5)
        self.assertGreater(len(set(a)), 20)
        self.assertNotEqual(a, self.io.frame(2.0))
        self.assertEqual(a, self.drawn(t=0.5, effect="spin", colour="rainbow"))  # half speed

    def test_every_effect_with_every_colour_draws_inside_the_ceiling(self):
        for effect in EFFECTS:
            for colour in (None, "blue", "rainbow"):
                for t in (0.0, 0.7, 3.1):
                    px = self.drawn(t, effect=effect, colour=colour)
                    self.assertEqual(len(px), light_io.PIXELS)
                    self.assertTrue(all(0 <= v <= light_io.CEILING + 1e-6 for p in px for v in p), (effect, colour))
        self.assertEqual(set(self.drawn(effect="off")), {(0, 0, 0)})

    def test_the_brain_is_told_what_is_wrong(self):
        robot = Robot(Bus("lighttest"), lambda *a, **k: None)
        robot.light_effect("spin", "rainbow", speed=0.5)
        for bad in (("twirl",), ("spin", "mauve"), ("spin", "rainbow", 0.5)):
            with self.assertRaises(ValueError):
                robot.light_effect(*bad)


if __name__ == "__main__":
    unittest.main()
