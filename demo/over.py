"""The lamp's lines laid over somebody else's track, for the shows in dance.py. Such a track is not ours: it stays in demo/private, out of git.
python3 demo/over.py 529|hips"""
import array
import sys
import wave
from pathlib import Path

HERE, RATE = Path(__file__).parent, 24000
LEAD = 1.75  # seconds before the track's first beat, for the first line
# track, seconds to its first beat, seconds a beat, how often it goes back from which beat to which; line and the beat it starts on
TRACKS = {"529": ("track.wav", 0.0, 0.462, 0, 0, 0, [(0, -3.6), (1, 7), (2, 12.6), (3, 17.8), (4, 27.3)]),
          "hips": ("track2.wav", 0.14, 0.4615, 2, 34, 18, [(0, -3.6), (1, 11), (2, 20.5), (3, 36.5), (1, 51), (4, 68)])}

name, first, beat, times, back_from, back_to, said = TRACKS[sys.argv[1]]
with wave.open(str(HERE / "private" / name)) as w:
    assert (w.getnchannels(), w.getframerate()) == (1, RATE)
    track = array.array("h", w.readframes(w.getnframes()))
at_beat, seam = lambda n: round((first + n * beat) * RATE), int(0.012 * RATE)
song = track[:at_beat(back_from)] if times else track[:]
for n in range(times):
    here = track[at_beat(back_to):at_beat(back_from) if n < times - 1 else len(track)]
    for i, old in enumerate(track[at_beat(back_from):at_beat(back_from) + seam]):  # over into it, without a click
        here[i] = int(here[i] * i / seam + old * (1 - i / seam))
    song.extend(here)
out = [0.0] * int((LEAD + len(song) / RATE + 2.4) * RATE)
start = int((LEAD - first) * RATE)
for i, v in enumerate(song):
    out[start + i] = v / 32768 * min(1, (len(song) - i) / (0.25 * RATE))
for n, when in said:
    pcm = array.array("h", (HERE / f"lines/line{n}.pcm").read_bytes())
    at, fade = int((LEAD + when * beat) * RATE), int(0.06 * RATE)
    for i in range(-fade, len(pcm) + fade):
        if 0 <= at + i < len(out):
            out[at + i] *= 1 - 0.6 * min(1, (i + fade) / fade, (len(pcm) + fade - i) / fade)
            if 0 <= i < len(pcm):
                out[at + i] += 0.72 * pcm[i] / 32768
with wave.open(str(HERE / "private" / f"{sys.argv[1]}.wav"), "wb") as w:
    w.setparams((1, 2, RATE, 0, "NONE", ""))
    w.writeframes(array.array("h", (int(32000 * max(-1, min(1, v))) for v in out)).tobytes())
