"""The song for demo/dance.py, made here from nothing (so it is free to post): 131.6 beats a minute, four beats in, 32 to dance, one last hit,
and what the lamp says in between (lines/, recorded in its own voice). python3 demo/song.py demo/dance.wav"""
import array
import math
import random
import sys
import wave
from pathlib import Path

RATE, BEAT = 24000, 0.456  # the rate of the voice
INTRO, DANCE = 4, 32
random.seed(4)
out = array.array("d", bytes(8 * int(RATE * (BEAT * (INTRO + DANCE) + 2.6))))


def put(beat, sound, loud=1.0):
    at = int((beat + INTRO) * BEAT * RATE)
    for i, v in enumerate(sound[:max(0, len(out) - at)]):
        out[at + i] += v * loud


def made(seconds, f):
    return [f(i / RATE) for i in range(int(seconds * RATE))]


def hiss(seconds, fall):
    last, sound = 0.0, []
    for i in range(int(seconds * RATE)):
        now = random.uniform(-1, 1)
        sound.append((now - last) * 0.5 * math.exp(-i / RATE * fall))  # only its high part
        last = now
    return sound


def tone(note, seconds, fall, voices=((1, 1), (2, 0.4), (3, 0.2))):
    f = 440 * 2 ** ((note - 69) / 12)
    return made(seconds, lambda t: sum(a * math.sin(2 * math.pi * f * n * t) for n, a in voices) * math.exp(-t * fall) * min(1, t * 300) * min(1, (seconds - t) * 60))


kick = made(0.28, lambda t: math.sin(2 * math.pi * (48 * t + 5.5 * (1 - math.exp(-t * 28)))) * math.exp(-t * 11))
clap = [0.0] * int(0.2 * RATE)
for late in (0, 0.011, 0.023):
    for i, v in enumerate(hiss(0.15, 26)):
        clap[int(late * RATE) + i] += v
hat, open_hat = hiss(0.05, 90), hiss(0.16, 22)

# A minor, F, C, G: a chord each four beats; a tune of its own over it
CHORDS = [(57, 60, 64), (53, 57, 60), (48, 52, 55), (55, 59, 62)]
TUNE = [[(0, 76), (.75, 74), (1.5, 72), (2, 69), (3, 72), (3.5, 74)], [(0, 72), (.75, 72), (1.5, 69), (2.5, 65), (3, 69), (3.5, 72)],
        [(0, 79), (.75, 76), (1.5, 72), (2, 76), (3, 74), (3.5, 72)], [(0, 74), (.75, 71), (1.5, 74), (2, 79), (3, 74), (3.5, 71)]]
for b in range(-INTRO, 0):
    put(b, clap, 0.5)
    put(b + 0.5, hat, 0.5)
for n, note in enumerate((69, 72, 76, 81)):
    put(-1 + n / 4, tone(note, 0.12, 14), 0.25)
for b in range(DANCE):
    last_before_part = b in (15, 31)
    put(b, kick, 0.95)
    if b % 2:
        put(b, clap, 0.9)
    put(b + 0.5, open_hat, 0.5)
    for q in (0.25, 0.75):
        put(b + q, hat, 0.35)
    if last_before_part:
        for q in range(4):
            put(b + q / 4, clap, 0.4 + 0.15 * q)
    chord = CHORDS[b // 4 % 4]
    for q, up in ((0.5, 0), (0.75, 12)):
        put(b + q, tone(chord[0] - 12 + up, 0.18, 7, ((1, 1), (2, 0.6), (3, 0.35), (4, 0.2))), 0.42)
    for note in chord:
        put(b + 0.5, tone(note + 12, 0.16, 12), 0.10)
for bar in range(DANCE // 4):
    for when, note in TUNE[bar % 4]:
        put(bar * 4 + when, tone(note + (12 if bar >= 4 and bar % 2 else 0), 0.3, 9, ((1, 1), (2, 0.25), (4, 0.3))), 0.26)
put(DANCE, kick, 1.0), put(DANCE, clap, 1.0)
for note in (45, 57, 64, 69, 72, 76):
    put(DANCE, tone(note, 1.3, 3), 0.2)

loud = max(map(abs, out))
out = [math.tanh(1.6 * v / loud) / math.tanh(1.6) * 0.8 for v in out]
SAID = {0: -3.2, 1: 7, 2: 11.9, 3: 20.5, 4: 32.9}  # line: the beat it starts on
for n, beat in SAID.items():
    pcm = array.array("h", (Path(__file__).parent / f"lines/line{n}.pcm").read_bytes())
    at, fade = int((beat + INTRO) * BEAT * RATE), int(0.06 * RATE)
    for i in range(-fade, len(pcm) + fade):
        if 0 <= at + i < len(out):
            out[at + i] *= 1 - 0.62 * min(1, (i + fade) / fade, (len(pcm) + fade - i) / fade)  # the music makes room
            if 0 <= i < len(pcm):
                out[at + i] += 0.72 * pcm[i] / 32768
with wave.open(sys.argv[1], "wb") as w:
    w.setparams((1, 2, RATE, 0, "NONE", ""))
    w.writeframes(array.array("h", (int(32000 * max(-1, min(1, v))) for v in out)).tobytes())
