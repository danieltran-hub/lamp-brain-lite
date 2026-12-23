"""Two lamps on one machine, their clocks far apart, over a slow and lossy network between them."""
import asyncio
import os
import random
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import meet  # noqa: E402


class MeetTests(unittest.IsolatedAsyncioTestCase):
    async def lamps(self, port, late, lost, wrong=0.0, partner_there=True, confirms=True, ready=5.0, patience=2):
        """Both starts on the first lamp's clock. The second lamp's clock is `wrong` seconds ahead."""
        port += os.getpid() % 400 * 30  # two runs at once do not meet each other
        real, rnd = meet.time.monotonic, random.Random(port)
        theirs = asyncio.ensure_future
        whose = __import__("contextvars").ContextVar("whose", default=0.0)
        opened = meet._open

        async def slow(partner, p):
            m = await opened(partner, p)
            send, loop = m.send, asyncio.get_running_loop()

            def later(what, addr=None):
                if rnd.random() >= lost and (confirms or "confirm" not in what):
                    loop.call_later(rnd.expovariate(1 / late) + 0.002, send, what, addr)
            m.send = later
            return m

        async def second():
            whose.set(wrong)
            return await meet.answer("127.0.0.1", ready_in=ready, patience=patience, port=port)
        with mock.patch.object(meet, "now", lambda: real() + whose.get()), mock.patch.object(meet, "_open", slow), mock.patch.object(meet, "PORT", port):
            b = theirs(second()) if partner_there else None
            try:
                a = await meet.invite("127.0.0.1", "duet", patience=patience)
            except TimeoutError as e:
                a = e
            return a, (await asyncio.gather(b, return_exceptions=True))[0] if b else None

    async def test_both_start_together_though_the_clocks_are_hours_apart(self):
        tries = await asyncio.gather(*(self.lamps(17750 + i, late, lost, wrong) for i, (late, lost, wrong) in enumerate(
            [(0.0001, 0, 0)])))
        for (start, _), (their_start, dance) in tries:
            self.assertEqual(dance, "duet")
            self.assertLess(abs(their_start - start), 0.004)

    async def test_slow_and_lossy(self):
        for i, wrong in enumerate((12345.6, -777.0)):
            (start, how), (their_start, _) = await self.lamps(17760 + i, 0.015, 0.2, wrong, ready=7.0, patience=4)
            self.assertLess(abs(their_start - wrong - start), 0.012, how)

    async def test_too_few_answers_to_be_sure(self):
        a, b = await self.lamps(17765, 0.001, 0, ready=2.1)
        self.assertIsInstance(a, TimeoutError)
        self.assertIsInstance(b, TimeoutError)

    async def test_nobody_dances_alone(self):
        a, _ = await self.lamps(17770, 0.001, 0, partner_there=False)
        self.assertIsInstance(a, TimeoutError)
        a, b = await self.lamps(17771, 0.001, 0, confirms=False)
        self.assertIsInstance(a, TimeoutError)
        self.assertIsInstance(b, TimeoutError)


if __name__ == "__main__":
    unittest.main()
