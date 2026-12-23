"""The body starts afresh once a night, and never beside a person."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import nightly  # noqa: E402
import settings  # noqa: E402
from bus import Bus  # noqa: E402
from robot import Robot  # noqa: E402

CONF, ALONE, H = settings.DEFAULTS, {"someone": False}, 3600


class NightlyTests(unittest.IsolatedAsyncioTestCase):
    def test_only_at_night_alone_idle_and_once(self):
        self.assertTrue(nightly.due(30 * H, 23, CONF, ALONE, True))
        self.assertTrue(nightly.due(30 * H, 3, CONF | {"quiet_from": 5, "quiet_to": 5}, ALONE, True))
        for args in ((30 * H, 14, CONF, ALONE, True), (30 * H, 23, CONF, {"someone": True}, True), (30 * H, 23, CONF, None, True),
                     (30 * H, 23, CONF, {}, True), (30 * H, 23, CONF, ALONE, False), (5 * H, 6, CONF, ALONE, True), (None, 23, CONF, ALONE, True)):
            self.assertFalse(nightly.due(*args), args)

    async def test_looks_now_and_then_and_restarts_only_when_due(self):
        bus = Bus("nighttest", tempfile.mkdtemp(prefix="ni", dir="/tmp"))
        n, asked, due = nightly.Nightly(Robot(bus, lambda *a: None)), [], [False, True]
        old = nightly.due, nightly.restart_body, nightly.body_age

        async def restart():
            asked.append(1)
            return True

        async def age():
            return 30.0 * H
        nightly.due, nightly.restart_body, nightly.body_age = lambda *a: due.pop(0), restart, age
        try:
            self.assertFalse(await n.look(True))  # just started: too early to look
            n.next = 0
            self.assertFalse(await n.look(True))
            n.next = 0
            self.assertTrue(await n.look(True))
            self.assertFalse(await n.look(True))  # not again at once
        finally:
            nightly.due, nightly.restart_body, nightly.body_age = old
            bus.close()
        self.assertEqual(asked, [1])


if __name__ == "__main__":
    unittest.main()
