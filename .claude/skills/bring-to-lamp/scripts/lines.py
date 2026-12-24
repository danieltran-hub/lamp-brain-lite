"""On the lamp: its own voice into files, for lines that go into a song (demo/lines/*.pcm: one channel, 16 bits, 24000 a second).

  scripts/lamp --sync .claude/skills/bring-to-lamp/scripts/lines.py
  scripts/lamp 'cd lamp-brain-lite && sudo -n /opt/lite/.venv/bin/python lines.py Matilda new00-left="Watch and learn!" new01-left="Ta-da!"'
  then copy /tmp/lines/*.pcm from the lamp into demo/lines

The key stays on the lamp. It counts towards the lamp's daily use of the speech service."""
import asyncio
import base64
import json
import re
import sys
from pathlib import Path

sys.path[:0] = ["/opt/lite/io", "/opt/lite/brain"]
import settings  # noqa: E402
import voice_io  # noqa: E402

OUT = Path("/tmp/lines")


async def one(voice: str, name: str, text: str):
    v = voice_io.VoiceIO.__new__(voice_io.VoiceIO)  # only its connection to the speech service
    v.key = Path(voice_io.CREDENTIAL).read_text().strip()
    v.conf = settings.DEFAULTS | {"voice": voice, "speed": 1.1, "stability": 0.3}  # livelier than when it talks
    ws, _ = await v._open_tts()
    pcm = b""
    await ws.send(json.dumps({"text": text + " ", "flush": True}))
    await ws.send(json.dumps({"text": ""}))
    async for raw in ws:
        d = json.loads(raw)
        if d.get("audio"):
            pcm += base64.b64decode(d["audio"])
        if d.get("isFinal"):
            break
    await ws.close()
    (OUT / f"{name}.pcm").write_bytes(pcm)
    print(f"{name}: {len(pcm) / 48000:.2f} s  {text}")


async def main(voice: str, *lines: str):
    OUT.mkdir(exist_ok=True)
    lines = [line.partition("=")[::2] for line in lines]
    assert lines and all(re.fullmatch(r"[\w-]+", n) and t for n, t in lines), "NAME=\"text\" for each line"
    for k in range(0, len(lines), 4):
        await asyncio.gather(*(one(voice, n, t) for n, t in lines[k:k + 4]))

asyncio.run(asyncio.wait_for(main(*sys.argv[1:]), 80))
