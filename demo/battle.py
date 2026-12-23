"""The song of the battle (duet.py battle), which is not ours: half a minute of "Carol of the Bells, Symphonic Jerk Drill Remix" by Calton Hazaut. It stays in
demo/private, out of git: battle-track.wav, one channel, 24000 a second. python3 demo/battle.py makes private/battle.wav, softer where a lamp speaks, and what each
lamp says, battle-left.wav and battle-right.wav"""
import array
import wave
from pathlib import Path

from duet import BATTLE_AT, BATTLE_S

HERE, RATE, UNDER = Path(__file__).parent, 24000, 0.45  # what is left of the music under a voice
DROP = 0.132 + 44 * BATTLE_S  # where the dance's beat 0 is in the track
LEVELS = [(-99, 1.6), (-1, 0.85)]  # how loud, from which beat on: the drop is much louder than what comes before
OVER = 48  # on this beat the track goes on: ours rings out instead
SAID = [("battle00-left", -23.4), ("battle01-right", -14.4), ("battle02-left", 6.6), ("battle03-right", 14), ("battle06-left", 30.6), ("battle07-right", 33), ("battle14-left", 43.6),
        ("battle14-right", 43.6)]


def save(name, pcm):
    with wave.open(str(HERE / "private" / name), "wb") as w:
        w.setparams((1, 2, RATE, 0, "NONE", ""))
        w.writeframes(array.array("h", (max(-32768, min(32767, int(v))) for v in pcm)).tobytes())


with wave.open(str(HERE / "private/battle-track.wav")) as w:
    assert (w.getnchannels(), w.getsampwidth(), w.getframerate()) == (1, 2, RATE)
    track = array.array("h", w.readframes(w.getnframes()))
frame = lambda beat: round((BATTLE_AT + beat * BATTLE_S) * RATE)  # noqa: E731
skip, end, back, song, loud = round((DROP - BATTLE_AT) * RATE), frame(OVER) - 480, round(2 * BATTLE_S * RATE), [], LEVELS[0][1]
for i in range(frame(OVER + 2.5)):
    loud += (next(k for b, k in reversed(LEVELS) if i >= frame(b)) - loud) * 0.002
    if i < end:
        song.append(loud * track[i + skip] * min(1, i / 1200, (end - i) / 480 + 0.4))
    else:  # its last two beats again, softer
        song.append(0.4 * song[i - back])
    song[-1] *= min(1, (frame(OVER + 2.5) - i) / (1.8 * RATE)) ** 1.3
level, says, free, last = [1.0] * len(song), {side: [0.0] * len(song) for side in ("left", "right")}, 0, None
for line, beat in SAID:
    pcm, at, fade = array.array("h", (HERE / f"lines/{line}.pcm").read_bytes()), frame(beat), int(0.08 * RATE)
    heard = [i for i in range(0, len(pcm), 240) if max(map(abs, pcm[i:i + 240])) > 300]
    pcm = pcm[heard[0]:heard[-1] + 1200]
    print(f"{line}: beats {beat:.1f} to {beat + len(pcm) / RATE / BATTLE_S:.1f}")
    assert (free <= at or beat == last) and at + len(pcm) <= len(song), "one into the other, or too late"  # on the same beat: together
    free, last, gain = max(free, at + len(pcm)), beat, min(1.3, 31000 / max(map(abs, pcm)))
    for i in range(-fade, min(len(pcm) + fade, len(song) - at)):
        level[at + i] = min(level[at + i], 1 - (1 - UNDER) * min(1, (i + fade) / fade, (len(pcm) + fade - i) / fade))
        if 0 <= i < len(pcm):
            says[line.split("-")[1]][at + i] = gain * pcm[i]
save("battle.wav", (v * k for v, k in zip(song, level)))
for side, pcm in says.items():
    save(f"battle-{side}.wav", pcm)
