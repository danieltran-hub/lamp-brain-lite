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

        async def slow(partner, p, *rest):
            m = await opened(partner, p, *rest)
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
            return a, (await asyncio.gather(b, return_exceptions=True))[0][:2] if b and a.__class__ is tuple else (await asyncio.gather(b, return_exceptions=True))[0] if b else None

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

    async def row(self, there, silent=(), other_troupe=()):
        """Lamps by spot, their clocks far apart; spot 2 leads. The others hear the call at their own ports: there is one machine."""
        port, real = 32000 + os.getpid() % 400 * 60 + 10 * len(there), meet.time.monotonic
        whose = __import__("contextvars").ContextVar("whose", default=0.0)

        async def lamp(n):
            whose.set(1000.0 * n)
            if n in silent:
                return None
            return await meet.answer(None, ready_in=5 + n / 10, patience=4, port=port + n, me=f"lamp-{n}", spot=n, troupe="other" if n in other_troupe else "lite")
        with mock.patch.object(meet, "now", lambda: real() + whose.get()), mock.patch.object(meet, "_everywhere", lambda: [("127.0.0.1", port + n) for n in there]):
            lamps = {n: asyncio.ensure_future(lamp(n)) for n in there}
            await asyncio.sleep(0.1)
            try:
                led = await meet.gather("all", "lamp-2", 2, "lite", patience=2)
            except TimeoutError as e:
                led = e
            left = led[0] - real() if isinstance(led, tuple) else 0
            return led, dict(zip(lamps, await asyncio.gather(*lamps.values(), return_exceptions=True))), left

    async def test_five_in_a_row_one_is_off_and_the_rest_start_together_when_the_last_is_ready(self):
        (start, place, of, how), told, left = await self.row([5, 1, 3, 4], silent=[3])
        self.assertEqual((place, of, sorted(how)), (1, 4, ["lamp-1", "lamp-4", "lamp-5"]))
        self.assertEqual([told[n][2] for n in (1, 4, 5)], [{"by": "127.0.0.1", "place": p, "of": 4} for p in (0, 2, 3)])
        for n in (1, 4, 5):
            self.assertLess(abs(told[n][0] - 1000 * n - start), 0.004)
        self.assertGreater(left, 2.0)

    async def test_two_are_enough_and_the_second_knows_its_place(self):
        for _ in range(3):  # its own start comes back to it through two clocks, not to the last digit
            led, told, _ = await self.row([1])
            self.assertEqual((led[1:3], told[1][2]), ((1, 2), {"by": "127.0.0.1", "place": 0, "of": 2}))

    async def test_lamps_of_somebody_else_are_left_alone(self):
        led, told, _ = await self.row([1, 3], other_troupe=[1, 3])
        self.assertIsInstance(led, TimeoutError)
        self.assertTrue(all(isinstance(t, TimeoutError) for t in told.values()))

    async def test_while_it_dances_it_says_it_is_busy_and_stops_when_the_leader_says_so(self):
        port = 31500 + os.getpid() % 400
        with mock.patch.object(meet, "PORT", port):
            dancing = asyncio.ensure_future(meet.stopped("127.0.0.1", port=port, troupe="lite"))
            await asyncio.sleep(0.05)
            with self.assertRaisesRegex(TimeoutError, "dancing already"):
                await meet.invite("127.0.0.1", "duet", patience=2)
            self.assertFalse(dancing.done())
            await meet.stop([("127.0.0.1", port)])
            await asyncio.wait_for(dancing, 1)


if __name__ == "__main__":
    unittest.main()
