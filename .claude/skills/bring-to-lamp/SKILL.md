---
name: bring-to-lamp
description: Turns a video, dance, song, pose or described movement into something the robot desk lamp really does, alone or with other lamps, with music, lights and spoken lines. Use it in lamp-brain-lite when the user gives a link, clip, picture or description and wants the lamp to do it ("make the lamp dance like this", "add a pose", "a dance for both lamps", "use this track"), or wants an existing dance changed (faster, longer, more hips, another song, a better ending).
---

# Bring it to life on the lamp

The lamp has five joints, a ring of 32 lights, a speaker, and no legs or arms. So do not copy a movement joint by joint. Find what makes it recognisable
(the beat, which part moves against which, the one big moment) and let the lamp do that.

Read before you write: [references/body.md](references/body.md) for any movement, and [references/shows.md](references/shows.md) as soon as there is music,
speech, or a second lamp. `T` below is `.claude/skills/bring-to-lamp/scripts`.

## 1. Choose the smallest thing that does it

| Wanted | Make |
|---|---|
| One move or pose, now | A `robot.move(...)` line. No new code |
| A pose or rhythm it should know from now on | An entry in `POSTURES` or `RHYTHMS` in `brain/motion.py`, and its word in `brain/prompt.py` |
| Several lamps doing one simple thing together | `invite({...}, at=...)`. No new code |
| A dance to a song | A show: a function of its own, `dance_<name>()` |
| A dance with roles for two | A show in `SHOWS` in `demo/duet.py`: one timeline, a part for each side |

Leave the `robot` object and the basic components (`os/`, `io/`) as they are, unless the user asks for a change there.

## 2. Look at the reference properly

```bash
python3 $T/look.py clip.mp4 /new/folder --fps 8      # sheets of 16 frames with their times, and track.wav
uv run $T/beats.py /new/folder/track.wav             # tempo, first beat, bass, tune and hats on every beat
```

Read **every** sheet. At 2 frames a second the hips and the quick head go missing, and the user notices. Write down, in beats rather than seconds:
which part of the body moves on which beat, what moves against it, where the drop is, what changes at it, how it ends, and for two dancers who stands on which side.

If you cannot see something, say so. Do not fill it in from what such dances usually look like. A link that will not download: say so, and ask for the file. Do not get around a
login or a block. Use the user's own browser only if they offer it, in a tab of your own, and leave their other tabs, cookies and logins alone.

## 3. Write it in beats

- Count from the music's own beat, with the tempo that beats.py measured. A tempo wrong by 1 in 150 is a quarter of a beat off after 15 seconds.
- Lay it in layers: a slow outline (the postures), a rhythm on top (hips, head against them, a dip on the beat), then lights and lines.
- Cut it into parts of 1.5 to 10 s that each begin and end standing, and put the cuts where the music breathes.
- Fit the movement to the song, never the other way round, and let the song **end**: a last hit that rings out, or a fade. A cut sounds like a fault.
- Finish with a bow towards the audience.

What this user has liked so far (their newer words win): small quick hips all the way through, the head thrown the opposite way, fast and energetic, lights that change every 1 to 2 seconds,
funny lines in the lamp's own voice, a rainbow at the end.

## 4. Check it before a lamp moves

```bash
python3 $T/check.py '[{"pose": "crouch", "with": "bounce"}, "tall"]'      # or: 529, battle, frames.json
```

Change what is `BAD`: the body would refuse it. `TRY` means it may be dropped half way; the estimate is strict, so a real lamp decides. If tipping was not checked, say so and begin
small. `scripts/sim` shows moves on a drawn lamp, but knows neither the reach map nor the servos' limits.

## 5. Try it on the lamp

1. Ask whether the space around the lamp is clear (two lamps: about two lamp-lengths between them), unless the user has just said so.
2. Is a lamp shared with other work? Take its lock if there is one, and give it back after.
3. The first time, small: `DUET_SIZE=0.3` for shows in `duet.py`, or smaller degrees. Then in full.
4. Record it (`$T/record.py`) and read the log of `lite-body` and `lite-dance`. "over" for every part, no "dropped", each part a few ms late at most.
5. "a hand holds it" is a person touching the lamp, not a fault in the dance: ask, and run it again.

You cannot see the lamp. Report what was measured, and ask the user how it **looks**. They judge that, and one round of their remarks is worth more than another hour of numbers.

## 6. Let people ask for it

Only once the user is happy with it: a name, a description in the words people use, and the wiring. The list is in
[references/shows.md](references/shows.md#wiring-a-new-show). Rehearse it with the real model, both the requests that should start it and those that should not
("merry christmas!" is a greeting, not a request for a show). Then put the same version on **every** lamp and see that the checksums agree: a lamp that is behind declines to dance.

## Rules that hold throughout

- **Other people's music and video stay out of git.** They go in `demo/private/`, which is ignored, and on the lamps. Say so when you hand over: whoever clones the repository gets the moves, not the song.
- Never print or commit keys, codes from the control page, or `.env`.
- Keep a copy before replacing or removing a dance the user has seen. "The first version was better" has happened.
- Commit and push only when asked.
- When you finish, say how to start it (the command, and what to say to the lamp) and what was not tried.
