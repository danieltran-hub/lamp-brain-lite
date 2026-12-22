"""Tests for poses in degrees -> the body's keyframes (the rules are moves.rs `check_reach`)."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import motion  # noqa: E402

FASTEST = [900, 1300, 1000, 800, 800]  # counts a second, moves.rs


class MotionTests(unittest.TestCase):
    def ok(self, frames):
        self.assertEqual((frames[0], frames[-1]), ([0] * 5, [0] * 5))
        self.assertTrue(1500 <= (len(frames) - 1) * motion.STEP_MS <= 10_000, len(frames))
        for a, b in zip(frames, frames[1:]):
            self.assertTrue(all(isinstance(v, int) for v in b))
            for j in range(5):
                self.assertLessEqual(abs(b[j] - a[j]) * 1000 / motion.STEP_MS, FASTEST[j])

    def test_every_joint_to_both_ends_is_taken_by_the_body(self):
        for name, (place, sign, low, high, _) in motion.JOINTS.items():
            for end in (low, high):
                frames = motion.frames([{name: end * 5}])
                self.ok(frames)
                far = max((f[place] for f in frames), key=abs)
                self.assertEqual(far, round(sign * end * motion.COUNTS))

    def test_poses_follow_each_other_and_a_joint_not_named_stays(self):
        frames = motion.frames([{"turn": 30, "nod": 10}, {"turn": -30}])
        self.ok(frames)
        left = min(frames, key=lambda f: f[2])
        self.assertEqual((left[2], left[0]), (-341, -114))

    def test_short_ones_are_long_enough_and_long_ones_refused(self):
        self.ok(motion.frames([{"nod": 1}], hold=0))
        with self.assertRaises(ValueError):
            motion.frames([{"turn": 100}, {"turn": -100}, {"turn": 100}])

    def test_the_old_form_says_what_is_wrong(self):
        for bad in ([[0.1, 0, 0, 0, 0]], [{"yaw": 3}], []):
            with self.assertRaises(ValueError):
                motion.frames(bad)


if __name__ == "__main__":
    unittest.main()
