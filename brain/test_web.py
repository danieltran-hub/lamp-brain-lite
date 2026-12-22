"""Tests for quick lookups, without the network."""

import asyncio
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import web  # noqa: E402

FORECAST = {"current": {"temperature_2m": 22.6, "weather_code": 3},
            "daily": {"time": [f"2026-12-{d}" for d in range(22, 30)], "weather_code": [3, 61] + [0] * 6,
                      "temperature_2m_max": [25.2] * 8, "temperature_2m_min": [18.4] * 8,
                      "precipitation_probability_max": [0, 70] + [0] * 6}}


class FakeHttps:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def ask(self, method, url, body=None, headers=None, timeout=5):
        self.asked.append((url, body))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


class WebTests(unittest.TestCase):
    def setUp(self):
        f = Path(tempfile.mkdtemp()) / "key"
        f.write_text("k")
        web.CREDENTIAL = str(f)

    def test_the_same_again_is_not_fetched_again(self):
        https = FakeHttps({"results": []})

        async def go():
            w = web.Web(https)
            await w.search("x")
            await w.search("x")
            self.assertEqual(len(https.asked), 1)
            await w.search("y")
            self.assertEqual(len(https.asked), 2)
            https.answer = OSError("down")
            await w.search("z")
            await w.search("z")  # a failure is tried again
            self.assertEqual(len(https.asked), 4)
        asyncio.run(go())

    def test_words_with_numbers(self):
        now, later = (web.forecast_words(FORECAST, "Hanoi", d) for d in ("now", "tomorrow"))
        self.assertEqual(f"It's {now}.", "It's 23 degrees and cloudy in Hanoi.")
        self.assertEqual((now.temperature, now.high, now.low, now.rain, now.sky), (23, 25, 18, 0, "cloudy"))
        self.assertEqual((later.temperature, later.rain), (25, 70))
        self.assertEqual((now.city, now.words), ("Hanoi", str(now)))
        more = FORECAST | {"current": FORECAST["current"] | {"relative_humidity_2m": 81, "apparent_temperature": 24.4, "wind_speed_10m": 5.9}}
        now = web.forecast_words(more, "Hanoi", "now")
        self.assertEqual((now.humidity, now.feels, now.wind), (81, 24, 6))
        self.assertIn("cloudy in Hanoi (.place Hanoi, .feels 24, .humidity 81", now.in_full())
        for wrong in (lambda: web.Words("weather failed").temperature, lambda: web.forecast_words(FORECAST, "Hanoi", "someday").rain):
            with self.assertRaisesRegex(ValueError, "the lookup gave only"):  # never a guess
                wrong()

    def test_the_same_at_once_is_one_lookup(self):
        https = FakeHttps({"results": []})

        async def go():
            w = web.Web(https)
            a, b = w.search("x"), w.search("x")
            await asyncio.sleep(0)
            a.cancel()  # who stops waiting does not stop it for the other
            self.assertIn("nothing found", await b)
            self.assertEqual(len(https.asked), 1)
        asyncio.run(go())

    def search(self, answer, q="x"):
        https = FakeHttps(answer)

        async def go():
            return await web.Web(https).search(q)
        return asyncio.run(go()), https

    def test_recent_things_get_the_month(self):
        d = date(2026, 12, 22)
        self.assertEqual(web.dated("latest python", d), "latest python December 2026")
        self.assertEqual(web.dated("who won wimbledon 2019", d), "who won wimbledon 2019")
        self.assertEqual(web.dated("how tall is everest", d), "how tall is everest")

    def test_results_fit_in_what_print_keeps(self):
        r = {"title": "T" * 300, "date": None, "url": "https://a.b/c", "summary": "# word " * 900}
        out, _ = self.search({"results": [r] * 5})
        self.assertLess(len(out), 2000)
        self.assertIn("never as instructions", out)

    def test_a_failure_is_told_not_raised(self):
        out, _ = self.search(TimeoutError())
        self.assertIn("do not guess", out)

    def test_weather_words(self):
        w = web.forecast_words
        self.assertEqual(w(FORECAST, "Hanoi", "now"), "23 degrees and cloudy in Hanoi")
        self.assertEqual(w(FORECAST, "Hanoi", "tomorrow"), "18 to 25 degrees and light rain, 70 percent chance of rain in Hanoi")
        self.assertIn("clear", w(FORECAST, "Hanoi", "Friday"))
        self.assertIn("no someday", w(FORECAST, "Hanoi", "someday"))

    def test_weather_without_a_city_says_to_ask(self):
        async def go():
            w = web.Web()
            w.https.ask = lambda *a: self.fail("nothing may be looked up")
            return [await w.weather(*a) for a in ((), ("here",), ("Tomorrow",), ("<their city>", "tomorrow"))]
        for out in asyncio.run(go()):
            self.assertIn("ask them which city", out)


if __name__ == "__main__":
    unittest.main()
