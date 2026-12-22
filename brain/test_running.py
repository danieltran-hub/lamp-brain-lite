"""Tests for telling which line of the brain's code is running."""

import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from running import Running  # noqa: E402
from steps import StepRunner  # noqa: E402

LOOP = '''import asyncio
await asyncio.sleep(0.05)

async def colours():
    x = 1
    while True:
        await asyncio.sleep(0.01)

asyncio.create_task(colours())
for i in range(3):
    x = i
    await asyncio.sleep(0.05)
'''


class RunningTests(unittest.TestCase):
    def test_lines_loops_and_stopping(self):
        async def go():
            look = Running()
            look.watch_over(asyncio.get_running_loop())
            r = StepRunner({}, None)
            for i in range(0, len(LOOP), 7):
                r.feed(LOOP[i:i + 7])
            r.finish()
            await asyncio.sleep(0.02)
            self.assertEqual(look.now(r)["reply"]["line"], 2)
            await asyncio.sleep(0.08)
            now = look.now(r)
            self.assertEqual((now["reply"]["state"], now["reply"]["line"]), ("running", 12))
            self.assertEqual([(d["name"], d["line"]) for d in now["loops"]], [("colours", 4)])
            self.assertTrue(now["loops"][0]["code"].startswith("async def colours():"))
            self.assertTrue(now["loops"][0]["code"].endswith("sleep(0.01)"))
            await r.wait()
            now = look.now(r)
            self.assertEqual((now["reply"]["state"], now["reply"]["line"]), ("done", None))
            self.assertEqual(look.new(0), ["colours"])
            self.assertEqual(look.new(0), [])  # told once
            self.assertEqual(look.stop("other"), 0)
            self.assertEqual(look.stop("colours"), 1)
            await asyncio.sleep(0.01)
            self.assertEqual(look.now(r)["loops"], [])
        asyncio.run(go())

    def test_an_error_names_the_line_of_the_reply(self):
        async def go():
            r = StepRunner({}, None)
            r.feed("x = 1\ny = 2\n\nz = x / 0\n")
            r.finish()
            await r.wait()
            self.assertIn("line 4", r.errors[0])
            now = Running().now(r)["reply"]
            self.assertEqual((now["state"], now["line"]), ("failed", 4))
        asyncio.run(go())

    def test_every_task_is_kept(self):
        async def go():
            told = []
            look, ns = Running(lambda *a: told.append(a)), {"asyncio": asyncio, "out": []}
            look.watch_over(asyncio.get_running_loop())

            async def reply(code):
                r = StepRunner(ns, None)
                r.feed(code)
                r.finish()
                await r.wait()
                return r.errors
            names = lambda: [d["name"] for d in look.left()]  # noqa: E731
            loop = "async def spin():\n    while True:\n        out.append(1)\n        await asyncio.sleep(0.01)\n\n"
            self.assertEqual(await reply(loop + "asyncio.create_task(spin())\nasyncio.ensure_future(spin())\n"), [])
            self.assertEqual(names(), ["spin", "spin_2"])
            await reply(loop + "asyncio.get_event_loop().create_task(spin())\n")  # the same wish again: one, not three
            self.assertEqual(names(), ["spin"])
            # what the reply waits for is its own, and gone with it
            self.assertEqual(await reply("async def one(i):\n    await asyncio.sleep(0.01)\n    out.append(i)\n\nawait asyncio.gather(one(7), one(8))\n"), [])
            self.assertEqual(names(), ["spin"])
            self.assertTrue({7, 8} <= set(ns["out"]))
            # it breaks: the brain hears of it
            await reply("async def bad():\n    await asyncio.sleep(0.01)\n    1 / 0\n\nasyncio.create_task(bad())\n")
            await asyncio.sleep(0.05)
            self.assertIn("bad, which ran in the background, broke", told[-1][2])
            # it will not go: it goes
            await reply("async def stubborn():\n    for i in range(3):\n        try:\n            await asyncio.sleep(99)\n        except BaseException:\n            pass\n\n"
                        "t = asyncio.create_task(stubborn())\n")
            look.stop("stubborn")
            await asyncio.sleep(1.7)
            self.assertTrue(ns["t"].done())
            # not without end
            errors = await reply("".join(f"async def f{i}():\n    await asyncio.sleep(9)\n\n" for i in range(25)) + "".join(f"asyncio.create_task(f{i}())\n" for i in range(25)))
            self.assertIn("too much is running", errors[0])
            for d in look.left():
                look.stop(d["name"])
            self.assertEqual(names(), [])
        asyncio.run(go())


if __name__ == "__main__":
    unittest.main()
