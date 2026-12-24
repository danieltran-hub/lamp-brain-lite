# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy"]
# ///
"""Tempo, first beat, and what the music does on every beat.

  uv run beats.py track.wav [--bpm 147]        one channel, 16 bits, 24000 a second (look.py makes it)

A tempo and its half or double fit about equally well: listen, or see which one the dancers step to, then give it with --bpm for the table."""
import argparse
import wave

import numpy as np

p = argparse.ArgumentParser()
p.add_argument("wav"), p.add_argument("--bpm", type=float)
a = p.parse_args()
with wave.open(a.wav) as w:
    R = w.getframerate()
    assert (w.getnchannels(), w.getsampwidth(), R) == (1, 2, 24000), "one channel, 16 bits, 24000 a second"
    x = np.frombuffer(w.readframes(w.getnframes()), np.int16) / 32768
H, W = 120, 1024
X = np.abs(np.fft.rfft(np.lib.stride_tricks.sliding_window_view(x, W)[::H] * np.hanning(W)))
f, t = np.fft.rfftfreq(W, 1 / R), (np.arange(len(X)) * H + W / 2) / R


def onsets(lo, hi):
    d = np.maximum(0, np.diff(np.log1p(50 * X[:, (f >= lo) & (f < hi)]), axis=0)).sum(1)
    d = np.maximum(0, d - np.convolve(d, np.ones(81) / 81, "same"))
    return d / (d.std() or 1)


bands = [onsets(*b) for b in ((30, 160), (300, 2000), (2000, 11000))]
every = sum(bands)
at = t[1:len(every) + 1]
fit = lambda bpm: sum(abs((o * np.exp(-2j * np.pi * at * bpm / 60)).sum()) for o in bands)  # noqa: E731
if a.bpm:
    bpm = max(np.arange(a.bpm - 1, a.bpm + 1, 0.02), key=fit)
else:
    seen = []
    for b in sorted(np.arange(70, 180, 0.05), key=fit, reverse=True):
        if all(abs(b - c) > 1.5 for c in seen):
            seen.append(b)
        if len(seen) == 5:
            break
    print("tempo, best first:", ", ".join(f"{b:.1f} ({fit(b) / fit(seen[0]):.2f})" for b in seen))
    bpm = seen[0]
beat = 60 / bpm
first = (-np.angle((every * np.exp(-2j * np.pi * at / beat)).sum()) / (2 * np.pi) % 1) * beat
print(f"{bpm:.2f} beats a minute, {beat:.4f} s a beat, a beat at {first:.3f} s (then every beat; which one is the 1, the table shows)")


def loud(lo, hi):
    out = []
    for k in range(max(1, int((len(x) / R - first) / beat))):
        s = x[int((first + k * beat) * R):int((first + (k + 1) * beat) * R)]
        g = np.fft.rfftfreq(len(s), 1 / R)
        out.append(np.sqrt((np.abs(np.fft.rfft(s * np.hanning(len(s))))[(g >= lo) & (g < hi)] ** 2).sum()))
    out = np.array(out)
    return (out / (np.percentile(out, 97) or 1) * 9).round().clip(0, 9).astype(int)


rows = [loud(30, 160), loud(300, 3000), loud(5000, 11500)]
print("how strong on each beat, 0 to 9; a drop is where the bass jumps:\n beat   second   bass       tune       hats")
for k in range(0, len(rows[0]), 8):
    print(f"{k:5} {first + k * beat:8.2f}   " + "  ".join("".join(map(str, r[k:k + 4])).ljust(4) + " " + "".join(map(str, r[k + 4:k + 8])).ljust(4) for r in rows))
