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


if __name__ == "__main__":
    unittest.main()
