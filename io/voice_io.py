"""voice-io: the lamp's ears and mouth, nothing more. No decisions, no LLM.

  mic (device_micro2, 16 kHz) --> mic2/audio (json+pcm, for pai-name's wake word)
                              \\-> speech-to-text while listening --> voice/heard {text, finished}
  voice/say_stream {id, text, end, cancel?, at?} --> text-to-speech --> speaker --> voice/say_done {id, result}
      at: made ready now, spoken at that time (CLOCK_MONOTONIC_RAW), so that several lamps speak together: how long the speech service takes varies
  voice/state {state: resting|listening|thinking|speaking}; the body's mood follows it.

Listening opens on the wake word (name/heard), and for FOLLOW_S after the lamp has spoken,
so a reply needs no wake word. The wake word while the lamp speaks interrupts it. Without
echo cancellation the lamp does not listen to the room while it speaks.

Speech services: the Autonomous relay with the device credential (Deepgram-style STT,
ElevenLabs stream-input TTS). Both sockets are opened ahead of need: from the lamp a cold
TTS connect took 2.3 s and STT 0.8 s.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlencode

import websockets

sys.path.insert(0, str(Path(__file__).parent.parent / "brain"))
import settings  # noqa: E402
from bus import Bus  # noqa: E402
from window import Window, sentence_over  # noqa: E402

RELAY = os.environ.get("RELAY_WS", "wss://campaign-api.autonomous.ai/api/v1/ai/v1")
CREDENTIAL = os.environ.get("VOICE_CREDENTIAL", "/etc/pai/voice/credential")
MIC = os.environ.get("MIC_DEVICE", "device_micro2")
SPEAKER = os.environ.get("SPEAKER_DEVICE", "device_speaker")
TTS_MODEL = os.environ.get("TTS_MODEL", "eleven_flash_v2_5")
WAKE_NAME = os.environ.get("WAKE_NAME", "Lamp")
WAKE_S = float(os.environ.get("WAKE_S", "10"))
LISTEN_MAX_S = float(os.environ.get("LISTEN_MAX_S", "20"))
MOOD_SOCK = os.environ.get("BODY_MOOD_SOCK", "/run/pai-body/mood.sock")
FRAME = 640  # 20 ms of 16 kHz mono S16LE


STALLED_S = 2.0  # words with a time, not whole by then: the connection hangs (it took 0.6 to 1.5)
AHEAD_S = 0.9  # speech is told as done this long before it ends


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


async def _nothing():
    for _ in ():
        yield _


class Speaker:
    """One aplay kept running: writing PCM plays it at once. Cancel = restart it."""

    RATE = 24000

    def __init__(self):
        self.proc: asyncio.subprocess.Process | None = None
        self.until = 0.0  # monotonic time the written audio ends

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(
            "aplay", "-q", "-D", SPEAKER, "-f", "S16_LE", "-r", str(self.RATE), "-c", "1", "-t", "raw",
            "--buffer-time=120000", stdin=asyncio.subprocess.PIPE)

    async def write(self, pcm: bytes):
        if not self.proc or self.proc.returncode is not None:
            await self.start()
        self.proc.stdin.write(pcm)
        await self.proc.stdin.drain()
        now = time.monotonic()
        self.until = max(self.until, now) + len(pcm) / (2 * self.RATE)

    async def drained(self, ahead: float = 0.0):
        while (left := self.until - ahead - time.monotonic()) > 0:
            await asyncio.sleep(min(left, 0.05))

    async def cut(self):
        if self.proc and self.proc.returncode is None:
            self.proc.kill()
            await self.proc.wait()
        self.proc, self.until = None, 0.0
        await self.start()


class VoiceIO:
    def __init__(self):
        self.bus = Bus("voice")
        self.key = Path(CREDENTIAL).read_text().strip()
        self.speaker = Speaker()
        self.state = "resting"
        self.state_at = 0.0
        self.muted = False
        self.conf = settings.current(self.bus)  # volume, voice, language...: follows the control page
        self.passes = 0
        self.sent = ""  # already passed on, and still listening in case there is more
        self.more = False  # there was more: what the lamp was about to say is out of date
        self.window = Window(0, 0, 0)
        self.called = False  # by name, for what is being heard now
        self.listen_task: asyncio.Task | None = None
        self.stt_queue: asyncio.Queue[bytes | None] | None = None
        self.say_task: asyncio.Task | None = None
        self.say_id: str | None = None
        self.says: dict[str, asyncio.Task] = {}  # the one playing and those behind it
        self.held: set[str] = set()  # those of them that wait for their time
        self.say_queue: asyncio.Queue | None = None
        self._tts_ready: asyncio.Future | None = None

    # ---- state -------------------------------------------------------------------
    def set_state(self, state: str):
        if state != self.state:
            self.state, self.state_at = state, time.monotonic()
            log("state", state)
        self.bus.publish("voice/state", {"state": state}, kind="latest")

    async def mood_loop(self):
        """The body leans in while it listens and speaks; said again each second."""
        s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        while True:
            if self.state in ("listening", "thinking", "speaking"):
                try:
                    s.sendto(json.dumps({"mood": self.state, "level": 128}).encode(), MOOD_SOCK)
                except OSError:
                    pass
            self.bus.publish("voice/state", {"state": self.state}, kind="latest")
            # The brain may choose to say nothing (it was not spoken to): do not think forever.
            if self.state == "thinking" and time.monotonic() - self.state_at > 8:
                self.set_state("resting")
            controls = self.bus.latest("controls/state")
            muted = bool((((controls.data if controls else None) or {}).get("privacy") or {}).get("muted"))
            muted = muted or not self.conf["mic"]
            if muted and not self.muted and self.listen_task:
                self.listen_task.cancel()
                self.set_state("resting")
            self.muted = muted
            self.follow_settings()
            await asyncio.sleep(1.0)

    def follow_settings(self):
        old, self.conf = self.conf, settings.current(self.bus)
        if self._tts_ready and any(old[k] != self.conf[k] for k in ("voice", "speed", "stability")):
            stale, self._tts_ready = self._tts_ready, None  # opened ahead with the old voice
            stale.add_done_callback(lambda f: None if f.cancelled() or f.exception()
                                    else asyncio.ensure_future(f.result()[0].close()))
            self.prepare_tts()

    # ---- connections opened ahead ---------------------------------------------------
    def _tts_url(self):
        q = urlencode({"model_id": TTS_MODEL, "output_format": "pcm_24000", "inactivity_timeout": 60})
        return f"{RELAY}/ws/elevenlabs/text-to-speech/{settings.VOICES[self.conf['voice']][0]}/stream-input?{q}"

    async def _open_tts(self):
        ws = await websockets.connect(self._tts_url(), max_size=None,
                                      additional_headers={"authorization": f"Bearer {self.key}"})
        await ws.send(json.dumps({"text": " ", "voice_settings": {
            "stability": self.conf["stability"], "similarity_boost": 0.8, "speed": self.conf["speed"]},
                                  "generation_config": {"chunk_length_schedule": [50, 90, 120, 160]}}))
        return ws, time.monotonic()

    def prepare_tts(self):
        if self._tts_ready is None:
            self._tts_ready = asyncio.ensure_future(self._open_tts())

    async def take_tts(self):
        self.prepare_tts()
        fut, self._tts_ready = self._tts_ready, None
        try:
            ws, opened = await fut
            if time.monotonic() - opened > 50:  # the relay closes it after 60 s quiet
                await ws.close()
                ws, _ = await self._open_tts()
        except Exception:  # noqa: BLE001
            ws, _ = await self._open_tts()
        self.prepare_tts()  # the next one, ahead
        return ws

    def _stt_url(self):
        q = [("model", "nova-3-general"), ("encoding", "linear16"), ("sample_rate", "16000"),
             ("channels", "1"), ("language", self.conf["language"]), ("smart_format", "true"),
             ("interim_results", "true"), ("endpointing", "300"), ("vad_events", "true"),
             ("utterance_end_ms", "1000"), ("keyterm", WAKE_NAME)]
        return f"{RELAY}/ws/audio/transcriptions?{urlencode(q)}"

    async def take_stt(self):
        """Connected on demand: the relay drops an idle STT socket after 10 s. The mic's
        frames wait in the queue meanwhile, so nothing said is lost."""
        return await websockets.connect(self._stt_url(),
                                        additional_headers={"authorization": f"Token {self.key}"})

    # ---- microphone --------------------------------------------------------------------
    async def mic_loop(self):
        proc = await asyncio.create_subprocess_exec(
            "arecord", "-q", "-D", MIC, "-f", "S16_LE", "-r", "16000", "-c", "1", "-t", "raw",
            "--period-time=20000", stdout=asyncio.subprocess.PIPE)
        seq = 0
        while True:
            pcm = await proc.stdout.readexactly(FRAME)
            if self.muted:
                pcm = bytes(FRAME)  # silence, for the wake word too
            meta = json.dumps({"sample_rate": 16000, "channels": 1, "sample_format": "S16LE",
                               "sequence": seq}).encode()
            self.bus.publish("mic2/audio", None, kind="event", type_name="pai_msgs/Audio",
                             raw=meta + b"\n" + pcm, enc="json+pcm")
            seq += 1
            q = self.stt_queue
            if q is not None and self.state != "speaking":
                q.put_nowait(pcm)

    # ---- listening ---------------------------------------------------------------------
    def start_listening(self, why: str) -> None:
        if self.muted:  # the privacy slide
            return
        now = time.monotonic()
        if self.listen_task and not self.listen_task.done():
            if not self.sent:
                if why == "wake":  # called again: a fresh window
                    self.called = True
                    self.window = Window(now, WAKE_S, LISTEN_MAX_S)
                return
            self.listen_task.cancel()
        if why != "wake" and self.conf["follow_s"] <= 0:
            return
        self.called = why == "wake"
        self.window = Window(now, WAKE_S if why == "wake" else self.conf["follow_s"], LISTEN_MAX_S)
        self.listen_task = asyncio.ensure_future(self.listen(why))

    async def listen(self, why: str):
        log("listen:", why)
        self.set_state("listening")
        self.stt_queue = q = asyncio.Queue()
        ws = sender = None
        finals: list[str] = []
        partial, loudest = "", 0
        self.sent, self.more = "", False
        opened = time.monotonic()
        try:
            ws = await asyncio.wait_for(self.take_stt(), 5)

            async def send():
                nonlocal loudest
                while True:
                    pcm = await q.get()
                    loudest = max(loudest, max(abs(v) for v in memoryview(pcm).cast("h")))
                    await ws.send(pcm)

            sender = asyncio.ensure_future(send())
            while (left := self.window.left(time.monotonic())) > 0:
                try:
                    d = json.loads(await asyncio.wait_for(ws.recv(), min(left, 0.5)))
                except asyncio.TimeoutError:
                    continue
                t = d.get("type")
                if t == "SpeechStarted":
                    self.window.sound(time.monotonic())
                if t == "Results":
                    alt = (d.get("channel", {}).get("alternatives") or [{}])[0]
                    text = alt.get("transcript", "").strip()
                    if text:
                        if self.sent and not self.more:
                            log("there is more")
                            self.more = True
                            self.set_state("listening")
                            if self.say_task and not self.say_task.done():
                                self.say_task.cancel()  # nothing was heard of it yet
                        self.window.words(time.monotonic())
                        if d.get("is_final"):
                            finals.append(text)
                        partial = " ".join(finals + ([] if d.get("is_final") else [text]))
                        self.bus.publish("voice/heard", {"text": partial, "finished": False}, kind="event")
                    if d.get("speech_final") and finals:
                        if sentence_over(partial):
                            # Pass it on at once, and listen on until the lamp makes a sound:
                            # "What do you see? <breath> And where are you?" is one question.
                            self.pass_on(partial)
                        else:
                            log("a breath after:", partial)
                        self.window.breath(time.monotonic())
        except asyncio.CancelledError:  # the lamp is answering
            partial = ""
            raise
        except Exception as e:  # noqa: BLE001
            log("listen failed:", e)
        finally:
            if self.stt_queue is q:
                self.stt_queue = None
            self.more = False
            if sender:
                sender.cancel()
            if ws is not None:
                asyncio.ensure_future(ws.close())  # not waited for: it took part of the reply's time
            log(f"mic closed after {time.monotonic() - opened:.1f} s, loudest {loudest * 100 // 32768}%")
        if partial and partial != self.sent:
            if not sentence_over(partial) and len(partial.split()) < 4:
                partial += " ... (the rest was not heard)"
            self.pass_on(partial)
        elif not partial:
            self.set_state("resting")
        self.sent = ""

    def pass_on(self, text: str) -> None:
        log("heard:", text)
        self.sent, self.more = text, False
        self.set_state("thinking")
        self.bus.publish("voice/heard", {"text": text, "finished": True, "called": self.called}, kind="event")
        self.prepare_tts()

    async def pass_loop(self):
        """The brain had nothing to say to that: listen on, twice at most, so that saying it
        again needs no wake word and a room's chatter still ends the talk."""
        async for _ in self.bus.subscribe("voice/passed"):
            if self.state == "thinking":
                self.set_state("resting")
                self.passes += 1
                if self.passes <= 2:
                    self.start_listening("follow-up")

    async def wake_loop(self):
        sub = self.bus.subscribe("name/heard")
        async for _ in sub:
            if self.state == "speaking" and self.say_task:
                log("wake word while speaking: interrupting")
                await self.interrupt(self.held)  # what is held for its time stays: it may have been another lamp that said "lamps"
            self.passes = 0
            self.start_listening("wake")

    # ---- speaking ------------------------------------------------------------------------
    async def interrupt(self, but=()):
        for sid, t in list(self.says.items()):
            if sid not in but:
                t.cancel()
        await self.speaker.cut()

    async def hush_loop(self):
        async for _ in self.bus.subscribe("voice/hush"):
            await self.interrupt()

    async def say_loop(self):
        sub = self.bus.subscribe("voice/say_stream", queue_max=4096)
        async for m in sub:
            d = m.data or {}
            sid = d.get("id")
            if d.get("cancel"):
                if sid in self.says:
                    await self.interrupt()
                continue
            if sid != self.say_id:  # a new utterance: queue behind the one playing
                self.say_id = sid
                self.say_queue = asyncio.Queue()
                prev = self.say_task
                self.say_task = asyncio.ensure_future(self.speak(sid, self.say_queue, prev, d.get("follow", True), d.get("at")))
                self.says[sid] = self.say_task
                self.say_task.add_done_callback(lambda _, sid=sid: self.says.pop(sid, None))
            if d.get("text"):
                self.say_queue.put_nowait(d["text"])
            if d.get("end"):
                self.say_queue.put_nowait(None)

    @staticmethod
    async def _whole(ws) -> bytes:
        pcm = b""
        async for raw in ws:
            d = json.loads(raw)
            pcm += base64.b64decode(d.get("audio") or "")
            if d.get("isFinal"):
                break
        return pcm

    async def speak(self, sid: str, q: asyncio.Queue, prev: asyncio.Task | None, follow: bool = True, at: float | None = None):
        result, told = "spoken", False
        ws = sender = None
        try:
            if self.more and at is None:  # the person went on: this answers half a question
                raise asyncio.CancelledError
            ws, texts = await self.take_tts(), []

            async def send():
                # Flush once at the first clause boundary: ElevenLabs otherwise holds the
                # opening words until ~50 characters (measured: first audio 0.77 -> 0.6 s).
                sent, flushed = "", False
                while (text := await q.get()) is not None:
                    sent += text
                    texts.append(text)
                    msg = {"text": text, "try_trigger_generation": True}
                    if not flushed and re.search(r"[,.!?;:](\s|$)", sent):
                        msg["flush"] = flushed = True
                    await ws.send(json.dumps(msg))
                await ws.send(json.dumps({"text": ""}))  # end of input: generate the rest

            sender = asyncio.ensure_future(send())
            if at is not None:
                self.held.add(sid)
                pcm = b""
                try:
                    async with asyncio.timeout(STALLED_S):
                        pcm = await self._whole(ws)
                except Exception as e:  # noqa: BLE001
                    log(f"no speech yet, asking again on a new connection: {e!r}")
                    sender.cancel()
                    asyncio.ensure_future(ws.close())
                    ws, _ = await self._open_tts()
                    async with asyncio.timeout(10):
                        await ws.send(json.dumps({"text": "".join(texts) + " ", "try_trigger_generation": True}))
                        await ws.send(json.dumps({"text": ""}))
                        pcm = await self._whole(ws)
                spare = at - time.clock_gettime(time.CLOCK_MONOTONIC_RAW)
                await asyncio.sleep(max(0, spare))
                self.held.discard(sid)
                if self.listen_task and not self.listen_task.done():
                    self.listen_task.cancel()
                self.set_state("speaking")
                late = time.clock_gettime(time.CLOCK_MONOTONIC_RAW) - at
                await self.speaker.write(pcm)
                log(f"spoken at its time: {1000 * late:.0f} ms late, ready {spare:.2f} s before, {len(pcm) / 2 / self.speaker.RATE:.2f} s long")
            t0, first = time.monotonic(), None
            async for raw in ws if at is None else _nothing():
                d = json.loads(raw)
                if d.get("audio"):
                    if first is None:
                        first = time.monotonic()
                        if prev and not prev.done():  # made ready while the one before it was still heard
                            await asyncio.wait({prev})
                        if self.listen_task and not self.listen_task.done():
                            self.listen_task.cancel()  # no echo cancellation: deaf while speaking
                        self.set_state("speaking")
                        log(f"first audio {1000 * (first - t0):.0f} ms after the first text" + (
                            f", {1000 * max(0, time.monotonic() - self.speaker.until):.0f} ms after the part before" if prev and self.speaker.until > t0 else ""))
                    await self.speaker.write(base64.b64decode(d["audio"]))
                if d.get("isFinal"):
                    break
            if prev and not prev.done():
                await asyncio.wait({prev})
            # Told a little before the last word is out: the next part, and the movement that goes
            # with it, are then ready the moment this one ends.
            await self.speaker.drained(AHEAD_S)
            self.bus.publish("voice/say_done", {"id": sid, "result": result}, kind="event")
            told = True
            await self.speaker.drained()
        except asyncio.CancelledError:
            result = "interrupted"
        except Exception as e:  # noqa: BLE001
            log("speak failed:", e)
            result = f"failed: {e}"
        finally:
            self.held.discard(sid)
            if sender is not None:
                sender.cancel()
            if ws is not None:
                asyncio.ensure_future(ws.close())
            if not told:
                self.bus.publish("voice/say_done", {"id": sid, "result": result}, kind="event")
            if (self.say_id == sid or at is not None) and not self.more:
                self.set_state("resting")
                self.passes = 0
                if result == "spoken" and follow:  # a reply needs no wake word
                    self.start_listening("follow-up")

    async def lease_loop(self):
        while True:
            self.bus.alive()
            await asyncio.sleep(1)

    async def run(self):
        await self.speaker.start()
        self.prepare_tts()
        self.set_state("resting")
        log("voice-io ready")
        await asyncio.gather(self.mic_loop(), self.wake_loop(), self.pass_loop(), self.say_loop(), self.hush_loop(),
                             self.mood_loop(), self.lease_loop())


if __name__ == "__main__":
    asyncio.run(VoiceIO().run())
