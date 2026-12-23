"""Dances with a song, each a function of its own beside `robot`. The show itself is demo/dance.py, or demo/duet.py for two lamps. A track that
is not ours to publish is put on the lamp by hand. The speaker takes one program at a time, so the voice service pauses meanwhile: the show runs
as a unit of its own, and however it ends, the voice comes back."""

import asyncio
import os
from pathlib import Path

DEMO = Path(os.environ.get("DANCES", "/opt/lite/demo"))
PARTNER = Path(os.environ.get("DUET_CONFIG", "/var/lib/lite-brain/duet.json"))  # who the other lamp is, and which side this one stands on
UNIT = "lite-dance"
ALONE = 3  # what duet.py exits with when the other lamp does not answer


class Dances:
    def __init__(self, robot):
        self.robot, self.now = robot, None

    def api(self) -> dict:
        return {"dance_529": self.dance_529, "dance_xmas": self.dance_xmas, "dance_duet": self.dance_duet}

    def dance_529(self) -> asyncio.Task:
        """The 529 shake (529摇), the viral TikTok dance, to its own song; 16 seconds."""
        return self._once("529", "private/529.wav")

    def dance_xmas(self) -> asyncio.Task:
        """The Christmas dance, to an 8-bit medley of We Wish You a Merry Christmas and Jingle Bells; 35 seconds."""
        return self._once("xmas", "xmas.wav")

    def dance_duet(self) -> asyncio.Task:
        """The dance for two, with the lamp beside this one: it is asked, and both start at the same moment; 30 seconds."""
        return self._once("lead", "duet.py")

    def _once(self, name: str, song: str) -> asyncio.Task:
        if not self.now or self.now.done():
            self.now = asyncio.ensure_future(self._show(name, song))
        return self.now  # asked twice, danced once

    async def _show(self, name: str, song: str) -> str:
        if name == "lead" and not PARTNER.exists():
            self.robot.emit("high", "result", "no dance: this lamp has no partner lamp set up. Tell them")
            return "no partner"
        if not (DEMO / song).exists():
            self.robot.emit("low", "result", "the song of this dance is not on this lamp: danced a shimmy, without music")
            return await self.robot.gesture("shimmy")
        await asyncio.sleep(1)  # words of the same reply come first
        while self.robot.speaking:
            await asyncio.wait(set(self.robot.speaking.values()))
        show = await asyncio.create_subprocess_exec(
            "systemd-run", "--quiet", "--collect", "--wait", f"--unit={UNIT}", "--property=RuntimeMaxSec=90",
            "--property=ExecStopPost=/usr/bin/systemctl start lite-voice", f"--setenv=PAI_BUS_ROOT={self.robot.bus.root}",
            "/opt/lite/.venv/bin/python", str(DEMO / ("duet.py" if name == "lead" else "dance.py")), name)
        failed = await show.wait()
        for _ in range(40):  # what is said next needs a voice
            if self.robot.bus.has_listener("voice/say_stream"):
                break
            await asyncio.sleep(0.25)
        if failed == ALONE:
            self.robot.emit("high", "result", "no dance: the other lamp did not answer, it may be off or busy. Tell them")
            return "no partner"
        if failed:
            self.robot.emit("low", "result", "error: the dance broke off")
        return "failed" if failed else "danced"
