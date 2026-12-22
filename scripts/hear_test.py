"""On the lamp: play spoken questions with pauses into the real speech-to-text, through voice-io's own
listening code but without the microphone or speaker. Compares ending at the first pause (old) with
waiting for the sentence to end (new).   sudo /opt/lite/.venv/bin/python scripts/hear_test.py"""
import asyncio
import base64
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["PAI_BUS_ROOT"] = tempfile.mkdtemp(prefix="ht", dir="/tmp")
sys.path[:0] = [str(Path(__file__).parent.parent / d) for d in ("io", "brain")]
import websockets  # noqa: E402
import voice_io  # noqa: E402

CASES = [["What are you seeing now, and where are you now?"], ["What are you seeing now,", 0.7, "and where are you now?"], ["And", 0.8, "what is my name?"],
         ["Can you hear me?"]]


async def spoken(key: str, text: str) -> bytes:
    url = (f"{voice_io.RELAY}/ws/elevenlabs/text-to-speech/{voice_io.settings.VOICES["Rachel"][0]}/stream-input"
           f"?model_id={voice_io.TTS_MODEL}&output_format=pcm_16000")
    out = b""
    async with websockets.connect(url, max_size=None, additional_headers={"authorization": f"Bearer {key}"}) as ws:
        for t in (" ", text + " ", ""):
            await ws.send(json.dumps({"text": t}))
        async for raw in ws:
            d = json.loads(raw)
            out += base64.b64decode(d.get("audio") or "")
            if d.get("isFinal"):
                break
    return out


async def hear(pcm: bytes, old: bool) -> str:
    """What the brain ends up with; the lamp is taken to make its first sound 0.9 s after hearing."""
    v = voice_io.VoiceIO()
    v.prepare_tts = lambda: None
    voice_io.sentence_over = (lambda t: True) if old else SENTENCE_OVER
    sub = v.bus.subscribe("voice/heard")
    v.start_listening("wake")
    pcm += b"\0" * 32000 * 6
    since = None
    for i in range(0, len(pcm) - 640, 640):  # as fast as a microphone gives it
        if v.listen_task.done():
            break
        now = time.monotonic()
        since = (since or now) if v.sent and not v.more else None
        if since and (old or now - since > 0.9):
            v.listen_task.cancel()
            break
        if v.stt_queue is not None:
            v.stt_queue.put_nowait(pcm[i:i + 640])
        await asyncio.sleep(0.0195)
    await asyncio.gather(v.listen_task, return_exceptions=True)
    last = "(nothing)"
    while not sub.queue.empty():
        m = sub.queue.get_nowait()
        if m.data["finished"]:
            last = m.data["text"]
    v.bus.close()
    return last


SENTENCE_OVER = voice_io.sentence_over


async def main():
    voice_io.log = lambda *a: None
    key = Path(voice_io.CREDENTIAL).read_text().strip()
    texts = [p for c in CASES for p in c if isinstance(p, str)]
    clips = dict(zip(texts, await asyncio.gather(*(spoken(key, t) for t in texts))))
    for case in CASES:
        pcm = b"".join(clips[p] if isinstance(p, str) else b"\0" * (int(p * 16000) * 2) for p in case)
        said = " ".join(p if isinstance(p, str) else f"({p}s)" for p in case)
        was, now = await hear(pcm, True), await hear(pcm, False)
        print(f"said: {said}\n  old: {was}\n  new: {now}", flush=True)


asyncio.run(main())
