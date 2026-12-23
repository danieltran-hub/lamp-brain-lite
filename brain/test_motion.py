"""Tests for poses in degrees -> the body's keyframes (the rules are moves.rs `check_reach`)."""

import json
import sys
import unittest
from math import ceil, floor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent / "io"))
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

    def test_postures_by_name_turned_and_bent(self):
        first = motion.frames(["tall"])
        self.ok(first)
        self.assertIn([round(37 * motion.COUNTS), 0, 0, round(18 * motion.COUNTS), round(66 * motion.COUNTS)], first)
        bent = motion.plain({"pose": "droop", "left": 30, "down": 10, "hold": 1})
        self.assertEqual((bent["turn"], bent["nod"], bent["hold"]), (-30, motion.POSTURES["droop"]["nod"] - 10, 1))
        with self.assertRaises(ValueError):
            motion.frames(["heroic"])
        self.assertEqual(motion.frames([["sad", "stand"]]), motion.frames(["droop", "stand"]))

    def test_any_two_postures_fit_and_long_holds_are_shortened(self):
        for a in motion.POSTURES:
            for b in motion.POSTURES:
                self.ok(motion.frames([{"pose": a, "hold": 6}, {"pose": b, "right": 45, "hold": 6}]))

    def test_aside_turns_the_head_back_as_far_as_the_body_went(self):
        frames = motion.frames([{"pose": "aside_left", "hold": 1}])
        self.ok(frames)
        far = min(frames, key=lambda f: f[2])
        self.assertEqual((far[1], far[2]), (round(78 * motion.COUNTS), round(-78 * motion.COUNTS)))
        self.assertEqual(motion.plain({"head_right": 40}), {"tilt": 40})

    def test_hips_swing_while_the_face_stays(self):
        frames = motion.frames(["hips"])
        self.ok(frames)
        self.assertTrue(all(abs(f[1] + f[2]) <= 25 for f in frames))  # the head turns against the base
        sides = [f[2] > 0 for f in frames if abs(f[2]) > 150]
        self.assertGreaterEqual(sum(a != b for a, b in zip(sides, sides[1:])), 5)
        self.ok(motion.frames([{"pose": "hips", "left": 30}, "stand"]))

    def test_shimmy_shakes_the_head_against_the_hips(self):
        frames = motion.frames(["shimmy"])
        self.ok(frames)
        for f in frames:
            if abs(f[2]) > 100:
                self.assertLess(f[2] * (f[1] + f[2]), 0)  # where the face points is the other side

    def test_a_named_posture_after_aside_faces_ahead_again(self):
        self.assertIn(motion._frame(motion.plain("peek") | {}), motion.frames(["aside_left", "peek"]))
        self.assertNotIn("turn", motion.plain({"down": 5}))  # what is not a posture leaves the rest where it is

    def test_any_pose_blends_with_any_rhythms(self):
        import itertools
        for pose in motion.POSTURES:
            for some in itertools.combinations(motion.RHYTHMS, 2):
                self.ok(motion.frames([{"pose": pose, "with": list(some)}]))
        self.ok(motion.frames([{"pose": "tall", "seconds": 0.2, "with": list(motion.RHYTHMS), "beat": 1}]))
        rising = motion.frames([{"pose": "tall", "seconds": 4, "with": ["hips", "head"], "hold": 1}])
        on_the_way = [f for f in rising if 200 < f[4] < 600]
        self.assertTrue(min(f[2] for f in on_the_way) < -80 and max(f[2] for f in on_the_way) > 80)  # it swings while it rises
        self.assertLess(max(abs(f[2]) for f in motion.frames([{"with": {"hips": 0.4}}])), 100)
        self.assertEqual(motion.frames([{"pose": "tall", "with": "shimmy"}]), motion.frames([{"pose": "tall", "with": ["hips", "head"]}]))
        self.ok(motion.frames([{"pose": "tall", "with": "moonwalk"}]))

    def test_energy_sets_the_speed_and_every_mood_has_its_own_poses(self):
        piece = [{"pose": "tall", "seconds": 1, "with": "hips", "hold": 1}, {"pose": "crouch"}]
        slow, usual, quick = (sum(motion.parts(piece, pace=motion.pace(e)), []) for e in (0.0, 0.63, 1.0))
        self.assertTrue(len(slow) > len(usual) > len(quick), (len(slow), len(usual), len(quick)))
        for name in [*motion.POSTURES, *motion.DANCES]:
            for energy in (0, 0.5, 1):
                for some in motion.parts([{"pose": name, "with": list(motion.RHYTHMS)}, "recoil"], pace=motion.pace(energy)):
                    self.ok(some)
        for poses, rhythms in motion.MOODS.values():
            self.assertFalse(set(poses) - set(motion.POSTURES) - set(motion.DANCES) or set(rhythms) - set(motion.RHYTHMS))
        self.assertEqual(len(set(motion.MOODS.values())), len(motion.MOODS))
        self.assertEqual(motion.of_mood("lively, content, sleepy"), motion.MOODS["sleepy"])
        from life_io import Life
        life = Life(0)
        for life.energy in (0.2, 0.5, 0.9):  # every mood the life service can name is known here
            for life.curiosity in (0.2, 0.9):
                for life.sleepy in (0.1, 0.9):
                    words = life.words()
                    self.assertTrue("sleepy" in words or tuple(words.split(", ")) in motion.MOODS, words)

    def test_slower_when_asked(self):
        self.assertGreater(len(motion.frames([{"pose": "droop", "seconds": 4}])), len(motion.frames(["droop"])) + 15)

    def test_the_postures_and_the_ways_between_them_are_on_the_reach_map(self):
        reach = json.loads((Path(__file__).parent.parent / "deploy/reach/lamp-ee17.json").read_text())
        S, E, runs = reach["axes"]["shoulder"], reach["axes"]["elbow"], reach["safe_pitch_runs"]

        def safe(d):  # degrees from the map's own standing pose
            s, e, p = 2657 + d["shoulder"] * motion.COUNTS, 2602 + d["elbow"] * motion.COUNTS, 1772 - d["nod"] * motion.COUNTS
            i, j = (s - S[0]) / (S[1] - S[0]), (e - E[0]) / (E[1] - E[0])
            return all(any(low <= p <= high for low, high in runs[a][b]) for a in (floor(i), ceil(i)) for b in (floor(j), ceil(j)))
        for a, x in motion.POSTURES.items():
            for b, y in motion.POSTURES.items():
                for k in range(41):
                    self.assertTrue(safe({j: x[j] + (y[j] - x[j]) * k / 40 for j in ("shoulder", "elbow", "nod")}), (a, b, k))

    def test_the_old_form_says_what_is_wrong(self):
        for bad in ([[0.1, 0, 0, 0, 0]], [{"yaw": 3}], []):
            with self.assertRaises(ValueError):
                motion.frames(bad)


if __name__ == "__main__":
    unittest.main()
