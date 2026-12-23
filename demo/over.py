"""The lamp's lines laid over somebody else's track, for the 529 shake (dance.py). Such a track is not ours: it stays in demo/private, out of git."""
import array
import wave
from pathlib import Path

HERE, RATE = Path(__file__).parent, 24000
LEAD = 1.75  # seconds before the track's first beat, for the first line
BEAT = 0.462
SAID = [(0, -3.6), (1, 7), (2, 12.6), (3, 17.8), (4, 27.3)]  # line and the beat it starts on

with wave.open(str(HERE / "private/track.wav")) as w:
    assert (w.getnchannels(), w.getframerate()) == (1, RATE)
    song = array.array("h", w.readframes(w.getnframes()))
out = [0.0] * int((LEAD + len(song) / RATE + 2.4) * RATE)
start = int(LEAD * RATE)
for i, v in enumerate(song):
    out[start + i] = v / 32768 * min(1, (len(song) - i) / (0.25 * RATE))
for n, when in SAID:
    pcm = array.array("h", (HERE / f"lines/line{n}.pcm").read_bytes())
    at, fade = int((LEAD + when * BEAT) * RATE), int(0.06 * RATE)
    for i in range(-fade, len(pcm) + fade):
        if 0 <= at + i < len(out):
            out[at + i] *= 1 - 0.6 * min(1, (i + fade) / fade, (len(pcm) + fade - i) / fade)
            if 0 <= i < len(pcm):
                out[at + i] += 0.72 * pcm[i] / 32768
with wave.open(str(HERE / "private/529.wav"), "wb") as w:
    w.setparams((1, 2, RATE, 0, "NONE", ""))
    w.writeframes(array.array("h", (int(32000 * max(-1, min(1, v))) for v in out)).tobytes())
