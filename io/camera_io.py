"""camera-io: the lamp's eye. Keeps the last seconds in memory; decides nothing.

  /dev/video0 (MJPG 320x240) -> a ring of the last KEEP_S seconds, in RAM only, never on disk
  -> camera/motion {moving, amount}            on the lamp, twice a second or so
  camera/see {id, seconds, frames} -> camera/frame {id, i, n, ago_s, jpeg} x n   only when asked
  -> camera/state {open, why}

The ring means "look" answers at once with what just happened, instead of filming first.
Frames go out one by one in order: the model read 6 separate frames right 30/30 times, and the
same frames tiled in one picture 27/30, for about the same tokens and time (2026-12-22).
The privacy slide shuts the camera and empties the ring; so does not knowing where it is.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import sys
import time
from collections import deque
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

sys.path.insert(0, str(Path(__file__).parent.parent / "brain"))
from bus import Bus  # noqa: E402

DEVICE = os.environ.get("CAMERA_DEVICE", "/dev/video0")
KEEP_S = float(os.environ.get("CAMERA_KEEP_S", "8"))
MOST_FRAMES = 9
STILL_AFTER_S = 1.0  # the camera rides on the head: motion right after a move is its own
MOVED = 0.02  # share of the picture that must change


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def split_jpegs(buf: bytes) -> tuple[list[bytes], bytes]:
    """Whole JPEGs out of an MJPG byte stream, and what is left over."""
    out = []
    while True:
        start = buf.find(b"\xff\xd8\xff")
        if start < 0:
            return out, buf[-2:]
        end = buf.find(b"\xff\xd9", start)
        if end < 0:
            return out, buf[start:]
        out.append(buf[start:end + 2])
        buf = buf[end + 2:]


def pick(ring, now: float, seconds: float, frames: int) -> list[tuple[float, bytes]]:
    """`frames` frames spread evenly over the last `seconds`, oldest first, the newest always in."""
    got = [f for f in ring if now - f[0] <= seconds] or list(ring)[-1:]
    n = max(1, min(int(frames), MOST_FRAMES, len(got))) if got else 0
    if n <= 1:
        return got[-1:]
    return [got[round(i * (len(got) - 1) / (n - 1))] for i in range(n)]


def small(jpeg: bytes) -> Image.Image:
    im = Image.open(io.BytesIO(jpeg))
    im.draft("L", (80, 60))
    return im.convert("L").resize((40, 30))


def changed(a: Image.Image, b: Image.Image) -> float:
    """Share of the picture that changed, a change of the whole room's light left out."""
    shift = ImageStat.Stat(b).mean[0] - ImageStat.Stat(a).mean[0]
    diff = ImageChops.difference(a.point(lambda v: v + shift), b)
    return sum(diff.histogram()[25:]) / (40 * 30)


class CameraIO:
    def __init__(self):
        self.bus = Bus("camera")
        self.ring: deque[tuple[float, bytes]] = deque()
        self.open, self.why = False, "starting"
        self.last_small = None
        self.joints, self.body_moved = None, 0.0

    def allowed(self) -> tuple[bool, str]:
        m = self.bus.latest("controls/state", max_age_ms=3000)
        if m is None:
            return False, "the privacy slide cannot be read"
        muted = ((m.data or {}).get("privacy") or {}).get("muted")
        return (True, "") if muted is False else (False, "the privacy slide is closed")

    def body_still(self, now: float) -> bool:
        m = self.bus.latest("body/joint_states")
        pos = (m.data or {}).get("position") if m else None
        if pos and (self.joints is None or max(abs(a - b) for a, b in zip(pos, self.joints)) > 0.01):
            self.joints, self.body_moved = pos, now
        return now - self.body_moved > STILL_AFTER_S

    def on_frame(self, jpeg: bytes) -> None:
        now = time.monotonic()
        self.ring.append((now, jpeg))
        while self.ring and now - self.ring[0][0] > KEEP_S:
            self.ring.popleft()
        try:
            im = small(jpeg)
        except Exception:  # noqa: BLE001 - a torn frame
            self.ring.pop()
            return
        still = self.body_still(now)
        if self.last_small is not None and still:
            amount = changed(self.last_small, im)
            self.bus.publish("camera/motion", {"moving": amount > MOVED, "amount": round(amount, 3)}, kind="event")
        self.last_small = im if still else None

    async def capture(self) -> None:
        while True:
            ok, why = self.allowed()
            if not ok:
                self.shut(why)
                await asyncio.sleep(1)
                continue
            proc = await asyncio.create_subprocess_exec(
                "v4l2-ctl", "-d", DEVICE, "--set-fmt-video=width=320,height=240,pixelformat=MJPG",
                "--set-parm=5", "--stream-mmap", "--stream-to=-",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            buf, n = b"", 0
            try:
                while True:
                    piece = await asyncio.wait_for(proc.stdout.read(65536), 5)
                    if not piece:
                        why = "the camera stopped"
                        break
                    ok, why = self.allowed()
                    if not ok:
                        break
                    jpegs, buf = split_jpegs(buf + piece)
                    for j in jpegs:
                        n += 1
                        if n % 2:  # 5 a second from the camera, 2.5 kept
                            if not self.open:
                                self.open, self.why = True, ""
                                log("camera open")
                            self.on_frame(j)
            except asyncio.TimeoutError:
                why = "no picture for 5 s"
            finally:
                if proc.returncode is None:
                    proc.kill()
                await proc.wait()
                self.shut(why)
            await asyncio.sleep(2)

    def shut(self, why: str) -> None:
        self.ring.clear()
        self.last_small = None
        if self.open or why != self.why:
            log("camera shut:", why)
        self.open, self.why = False, why

    async def answer(self) -> None:
        async for m in self.bus.subscribe("camera/see"):
            d = m.data or {}
            now = time.monotonic()
            got = pick(self.ring, now, float(d.get("seconds", 3)), int(d.get("frames", 6)))
            if not self.open or not got:
                self.bus.publish("camera/frame", {"id": d.get("id"), "n": 0, "why": self.why or "no picture yet"},
                                 kind="event")
                continue
            log(f"looked: {len(got)} frames over {got[-1][0] - got[0][0]:.1f} s")
            for i, (at, jpeg) in enumerate(got):
                if len(jpeg) > 40_000:  # must fit one bus message
                    b = io.BytesIO()
                    Image.open(io.BytesIO(jpeg)).save(b, "JPEG", quality=60)
                    jpeg = b.getvalue()
                self.bus.publish("camera/frame", {"id": d.get("id"), "i": i, "n": len(got), "ago_s": round(now - at, 1),
                                                  "jpeg": base64.b64encode(jpeg).decode()}, kind="event")
                await asyncio.sleep(0.002)  # a reader holds few unread messages

    async def tell(self) -> None:
        while True:
            self.bus.publish("camera/state", {"open": self.open, "why": self.why}, kind="latest")
            self.bus.alive()
            await asyncio.sleep(1)

    async def run(self) -> None:
        await asyncio.gather(self.capture(), self.answer(), self.tell())


if __name__ == "__main__":
    asyncio.run(CameraIO().run())
