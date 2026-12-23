"""An 8-bit Christmas for dance_xmas, made here from nothing: We Wish You a Merry Christmas, Jingle Bells, and the first again a tone higher.
Both tunes are old and free to use. Two square waves, a triangle and noise, as in an old game console; what the lamp says in between is in
lines/. python3 demo/xmas.py demo/xmas.wav"""
import array
import math
import random
import sys
import wave
from pathlib import Path

RATE, BEAT = 24000, 0.462  # a beat of the dance; We Wish You goes in three to two of them, a bar a sway
INTRO, DANCE, TAIL = 4, 64, 3.2
random.seed(12)
out = array.array("d", bytes(8 * int(RATE * (BEAT * (INTRO + DANCE) + TAIL))))
NAMES = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
SIZE = 1024


def table(partials):
    return [sum(a * math.sin(2 * math.pi * n * i / SIZE + p) for n, a, p in partials) for i in range(SIZE)]


def pulse(duty, top):  # only what fits under half the rate, or high notes whistle
    return table([(n, 2 / (n * math.pi) * math.sin(math.pi * n * duty), math.pi / 2) for n in range(1, top + 1)])


WAVES = {(kind, top): pulse(kind, top) for kind in (0.5, 0.25, 0.125) for top in (4, 8, 16, 32)}
WAVES |= {("tri", top): table([(n, 0.8 * (-1) ** (n // 2) / n ** 2, 0) for n in range(1, 16, 2)]) for top in (4, 8, 16, 32)}


def midi(name):  # "F#5"
    return NAMES[name[0]] + ("#" in name) + 12 * (int(name[-1]) + 1)


def note(beat, pitch, beats, kind, loud, fall=3.0, shake=0.0):
    f = 440 * 2 ** ((pitch - 69) / 12)
    wave_ = WAVES[kind, max((t for t in (4, 8, 16, 32) if t * f < 11000), default=4)]
    at, n, phase, step = int((beat + INTRO) * BEAT * RATE), int(beats * BEAT * RATE), 0.0, f * SIZE / RATE
    for i in range(min(n, len(out) - at)):
        t = i / RATE
        level = math.ceil(15 * math.exp(-t * fall)) / 15  # sixteen steps of loudness, like the real thing
        out[at + i] += wave_[int(phase) % SIZE] * loud * level * min(1, i / 40, (n - i) / 120)
        phase += step * (1 + (shake * math.sin(2 * math.pi * 6 * t) if t > 0.15 else 0))


def noise(beat, seconds, loud, fall, every=1):
    at, v = int((beat + INTRO) * BEAT * RATE), 0.0
    for i in range(min(int(seconds * RATE), len(out) - at)):
        if i % every == 0:
            v = random.choice((-1, 1))
        out[at + i] += v * loud * math.exp(-i / RATE * fall)


def kick(beat, loud=0.5):
    at = int((beat + INTRO) * BEAT * RATE)
    for i in range(int(0.16 * RATE)):
        t = i / RATE
        out[at + i] += loud * math.copysign(1, math.sin(2 * math.pi * (50 * t + 5 * (1 - math.exp(-t * 35))))) * math.exp(-t * 20)


def bells(beat, loud=0.05):
    noise(beat, 0.07, loud, 45)
    note(beat, 103, 0.12, 0.125, loud * 1.3, 25)


CHORD = {"G": (55, 59, 62), "C": (55, 60, 64), "A": (57, 61, 64), "D": (54, 57, 62), "B": (54, 59, 63), "Em": (55, 59, 64)}
ROOT = {"G": 43, "C": 48, "A": 45, "D": 50, "B": 47, "Em": 40}
WISH = [("D5", 1), ("G5", 1), ("G5", .5), ("A5", .5), ("G5", .5), ("F#5", .5), ("E5", 1), ("E5", 1), ("E5", 1),
        ("A5", 1), ("A5", .5), ("B5", .5), ("A5", .5), ("G5", .5), ("F#5", 1), ("D5", 1), ("D5", 1),
        ("B5", 1), ("B5", .5), ("C6", .5), ("B5", .5), ("A5", .5), ("G5", 1), ("E5", 1), ("D5", .5), ("D5", .5),
        ("E5", 1), ("A5", 1), ("F#5", 1), ("G5", 2)]
JINGLE = [("B5", 1), ("B5", 1), ("B5", 2), ("B5", 1), ("B5", 1), ("B5", 2), ("B5", 1), ("D6", 1), ("G5", 1.5), ("A5", .5), ("B5", 4),
          ("C6", 1), ("C6", 1), ("C6", 1.5), ("C6", .5), ("C6", 1), ("B5", 1), ("B5", 1), ("B5", .5), ("B5", .5),
          ("D6", 1), ("D6", 1), ("C6", 1), ("A5", 1), ("G5", 4)]


def tune(start, notes, unit, up=0):
    at = start
    for name, long in notes:
        note(at, midi(name) + up, long * unit * 0.94, 0.5, 0.17, 1.6, 0.006)
        note(at, midi(name) + up - 12, long * unit * 0.94, 0.25, 0.06, 3)
        at += long * unit


def broken(beat, beats, chord, up):  # a chord, one note at a time, quickly
    three = [p + 12 + up for p in CHORD[chord]]
    for i in range(int(beats * 6)):
        note(beat + i / 6, three[i % 3], 1 / 6, 0.125, 0.07, 6)


def wish(start, up):
    third = 2 / 3
    tune(start - third, WISH, third, up)
    for bar, chord in enumerate(("G", "C", "A", "D", "B", "Em", "D", "G")):
        at = start + 2 * bar
        kick(at)
        note(at, ROOT[chord] + up, third, "tri", 0.42, 1)
        for k in (1, 2):
            noise(at + k * third, 0.05, 0.10, 60)
            bells(at + k * third)
            note(at + k * third, CHORD[chord][k] + up, third * 0.6, "tri", 0.26, 4)
        bells(at, 0.07)
        broken(at, 2, chord, up)


def jingle(start):
    tune(start, JINGLE, 1)
    for bar, chord in enumerate(("G", "G", "G", "G", "C", "G", "D", "G")):
        for b in range(4):
            at = start + 4 * bar + b
            kick(at) if b % 2 == 0 else noise(at, 0.13, 0.2, 24, 3)
            bells(at, 0.07), bells(at + 0.5)
            note(at, ROOT[chord], 0.45, "tri", 0.42, 1)
            note(at + 0.5, ROOT[chord] + 12, 0.4, "tri", 0.34, 1)
        broken(start + 4 * bar, 4, chord, 0)
    for q in range(4):  # rolls into the next
        noise(start + 31 + q / 4, 0.08, 0.1 + 0.03 * q, 35, 3)


for half in range(-6, 0):
    bells(half / 2, 0.08)
wish(0, 0), jingle(16), wish(48, 2)
kick(DANCE), noise(DANCE, 0.4, 0.15, 9)
for i, p in enumerate((57, 61, 64, 69, 73, 76, 81, 85, 88, 93)):  # up and away
    note(DANCE + i / 8, p, 1.2, 0.25, 0.11, 4)
note(DANCE, 45, 2.5, "tri", 0.4, 1.5)

loud = max(map(abs, out))
out = [math.tanh(1.5 * v / loud) / math.tanh(1.5) * 0.72 for v in out]
SAID = {0: -3.7, 1: 14.2, 2: 28.1, 3: 44.1, 4: 65.3}  # line: the beat it starts on, where the tune holds a note
for n, beat in SAID.items():
    pcm = array.array("h", (Path(__file__).parent / f"lines/xmas{n}.pcm").read_bytes())
    at, fade = int((beat + INTRO) * BEAT * RATE), int(0.06 * RATE)
    print(f"line {n}: beats {beat:.1f} to {beat + len(pcm) / RATE / BEAT:.1f}")
    for i in range(-fade, len(pcm) + fade):
        if 0 <= at + i < len(out):
            out[at + i] *= 1 - 0.65 * min(1, (i + fade) / fade, (len(pcm) + fade - i) / fade)
            if 0 <= i < len(pcm):
                out[at + i] += 0.72 * pcm[i] / 32768
with wave.open(sys.argv[1], "wb") as w:
    w.setparams((1, 2, RATE, 0, "NONE", ""))
    w.writeframes(array.array("h", (int(32000 * max(-1, min(1, v))) for v in out)).tobytes())
