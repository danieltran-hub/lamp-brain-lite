"""light-io: the 32-pixel WS2812 ring on /dev/spidev3.0, driven from the bus.

  light/command {on, colour, level 1-5}          a steady light (latest)
  light/effect  {effect, colour?, seconds?, speed?}   breathe | spin | rainbow | pulse | off (event)
  light/pixels  {pixels: [[r,g,b] x32]}          raw pixels (event; held until the next command)
  -> light/state {on, colour, level, effect, effect_colour}   colour is the steady one

One reflex, so a person sees the lamp is listening: while voice/state is listening the
light breathes gently. Encoding as in os/crates/ring: 10 low primer bytes, 32 GRB pixels
with MSB-first bits as 0xC0 (0) / 0xFC (1), 250 low reset bytes; SPI mode 0, 8 bits,
6.4 MHz. Channels are capped at CEILING (the product used at most 120 of 255).
"""

from __future__ import annotations

import asyncio
import colorsys
import fcntl
import math
import os
import struct
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "brain"))
from bus import Bus  # noqa: E402

DEVICE = os.environ.get("RING_DEVICE", "/dev/spidev3.0")
PIXELS = 32
CEILING = int(os.environ.get("RING_CEILING", "120"))
FPS = 40
PALETTE = {  # r, g, b at full scale; scaled by level and the ceiling
    "white": (255, 255, 255), "warm": (255, 170, 80), "orange": (255, 100, 10),
    "red": (255, 0, 0), "pink": (255, 60, 140), "purple": (150, 30, 255),
    "blue": (20, 60, 255), "cyan": (0, 220, 255), "green": (20, 255, 40), "yellow": (255, 220, 0),
}
LEVEL = {1: 0.12, 2: 0.28, 3: 0.5, 4: 0.75, 5: 1.0}
_BITS = [bytes(0xFC if (v >> (7 - i)) & 1 else 0xC0 for i in range(8)) for v in range(256)]


def encode(pixels: list[tuple[int, int, int]]) -> bytes:
    out = bytearray(10)
    for r, g, b in pixels:
        for v in (g, r, b):
            out += _BITS[max(0, min(CEILING, int(v)))]
    return bytes(out + bytearray(250))


class Ring:
    def __init__(self):
        self.fd = None
        try:
            self.fd = os.open(DEVICE, os.O_WRONLY)
            fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            fcntl.ioctl(self.fd, 0x40016B01, struct.pack("B", 0))         # SPI_IOC_WR_MODE
            fcntl.ioctl(self.fd, 0x40016B03, struct.pack("B", 8))         # SPI_IOC_WR_BITS_PER_WORD
            fcntl.ioctl(self.fd, 0x40046B04, struct.pack("I", 6_400_000))  # SPI_IOC_WR_MAX_SPEED_HZ
        except OSError as e:
            print(f"light-io: no ring ({e}); running without one", flush=True)
            self.fd = None

    def show(self, pixels):
        if self.fd is not None:
            os.write(self.fd, encode(pixels))


def scaled(colour: str, level: int, k: float = 1.0):
    r, g, b = PALETTE.get(colour, PALETTE["warm"])
    f = LEVEL.get(int(level), 0.5) * k * CEILING / 255
    return (r * f, g * f, b * f)


class LightIO:
    def __init__(self):
        self.bus = Bus("light")
        self.ring = Ring()
        self.steady = {"on": True, "colour": "warm", "level": 3}
        self.effect: dict | None = None
        self.raw: list | None = None
        self.voice = "resting"

    def frame(self, t: float):
        s = self.steady
        if self.raw is not None:
            return self.raw
        e = self.effect
        if e and e.get("until", 1e18) < t:
            self.effect = e = None
        if e:
            colour, kind = e.get("colour") or s["colour"], e["effect"]
            t *= e.get("speed", 1.0)
            if kind == "rainbow" or colour == "rainbow":
                f = CEILING * LEVEL[max(3, s["level"])]
                ring = [tuple(f * v for v in colorsys.hsv_to_rgb((i / PIXELS + t / 4) % 1, 1, 1)) for i in range(PIXELS)]
            else:
                ring = [scaled(colour, max(3, s["level"]))] * PIXELS
            k = 1.0
            if kind == "breathe":
                k = 0.35 + 0.65 * (0.5 + 0.5 * math.sin(t * 2 * math.pi / 3))
            elif kind == "pulse":
                k = max(0.15, abs(math.sin(t * math.pi * 2)))
            elif kind == "spin" and colour != "rainbow":  # a rainbow goes round whole, without the dark tail
                head = (t * 16) % PIXELS
                return [tuple(c * max(0.08, 1 - ((i - head) % PIXELS) / 10) for c in ring[i]) for i in range(PIXELS)]
            if kind != "off":
                return [tuple(c * k for c in pixel) for pixel in ring]
            if kind == "off":
                return [(0, 0, 0)] * PIXELS
        if not s["on"]:
            return [(0, 0, 0)] * PIXELS
        base = scaled(s["colour"], s["level"])
        if self.voice == "listening":  # the one reflex: a gentle breath while listening
            k = 0.7 + 0.3 * (0.5 + 0.5 * math.sin(t * 2 * math.pi / 1.6))
            return [tuple(c * k for c in base)] * PIXELS
        k = 0.9 + 0.1 * math.sin(t * 2 * math.pi / 7)  # alive at rest: a slow, small breath
        return [tuple(c * k for c in base)] * PIXELS

    def publish_state(self):
        e = self.effect or {}
        shown = None if not e or e["effect"] == "off" else "rainbow" if e["effect"] == "rainbow" else e.get("colour") or self.steady["colour"]
        self.bus.publish("light/state", self.steady | {"effect": e.get("effect"), "effect_colour": shown}, kind="latest")

    async def render(self):
        last = None
        while True:
            f = [tuple(int(round(c)) for c in p) for p in self.frame(time.monotonic())]
            if f != last:
                self.ring.show(f)
                last = f
            await asyncio.sleep(1 / FPS)

    async def follow(self, topic, fn):
        async for m in self.bus.subscribe(topic):
            try:
                fn(m.data or {})
            except Exception as e:  # noqa: BLE001
                print("light-io:", topic, e, flush=True)

    def on_command(self, d):
        self.raw = None
        self.effect = None
        self.steady = {"on": bool(d.get("on", True)), "colour": d.get("colour", self.steady["colour"]),
                       "level": int(d.get("level", self.steady["level"]))}
        self.publish_state()

    def on_effect(self, d):
        self.raw = None
        secs = d.get("seconds")
        self.effect = None if d.get("effect") in (None, "none") else {
            "effect": d["effect"], "colour": d.get("colour"), "speed": float(d.get("speed") or 1),
            "until": time.monotonic() + float(secs) if secs else 1e18}
        self.publish_state()

    def on_pixels(self, d):
        px = d.get("pixels") or []
        self.raw = [tuple(px[i % len(px)]) for i in range(PIXELS)] if px else None

    def on_voice(self, d):
        self.voice = d.get("state", "resting")

    async def run(self):
        last = self.bus.latest("light/command")
        if last and last.data:
            self.on_command(last.data)
        self.publish_state()
        await asyncio.gather(self.render(), self.follow("light/command", self.on_command),
                             self.follow("light/effect", self.on_effect),
                             self.follow("light/pixels", self.on_pixels),
                             self.follow("voice/state", self.on_voice), self.lease())

    async def lease(self):
        while True:
            self.bus.alive()
            self.publish_state()
            await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(LightIO().run())
