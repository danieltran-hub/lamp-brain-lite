# Shows: music, voice, lights, two lamps

Start from what is there: `demo/dance.py` for one lamp, `demo/duet.py` for two. Take over `play()`, `music()`, `stay()`, `shine()`, `shake()` and the
`finally:` block instead of writing them again.

## The song

- One channel, 16 bits, 24000 a second. Cut the piece the user named, and check the result against the seconds they gave ("since 37s" is not 40).
- The way of working: `private/<name>-track.wav` is the piece as it was, `demo/<name>.py` makes `private/<name>.wav` from it. See `demo/battle.py`.
- Begin on the beat, with a very short fade in. At the end let a last hit ring out, or fade over 1 to 2 s, and end the dance with it.
- Two songs one after the other need the same tempo or a real transition (a build-up, or a line spoken over it). A gap of silence sounds broken.
- A small speaker plays little bass. Evening out the loudness before a drop makes the quiet part audible.
- A track that is not the user's own is not to be published either in the repository or, as sound, in anything you send out. They may post their own video; the rights are theirs to look after: mention it once.

## The lines

- `scripts/lines.py` makes them in the lamp's own voice; it runs on the lamp, where the key is. Every line counts towards that lamp's daily use of the speech service. If that is used up, wait: do not get around it.
- Short: 1 to 2 s, 2 to 5 words. Place each by beat, where the tune leaves room. Not over the drop.
- Turn the music down to about 0.45 under a voice, with 0.08 s to go down and up.
- Two lamps take turns, each from its own speaker (`<name>-left.wav`, `<name>-right.wav`), with two voices. `demo/battle.py` refuses lines that run into each other.

## The lights

- The whole ring in one colour. Red and green side by side make a yellow table. 120 is as bright as a pixel goes.
- Another colour every 1 to 2 s, on a beat (`restless()`); much dimmer for the lamp that is not on show. Rainbow for the end.
- Put back the light that was there before, whatever happens.

## The frame around it

The speaker takes one program at a time. So a show stops `lite-voice`, plays, and starts it again in `finally:`, together with `robot.still(False)` and the old light. The brain runs shows as a unit of
their own (`lite-dance`), which brings the voice back even if the program is killed. Handle SIGTERM: a show gets interrupted half way sooner or later.

## Two lamps or more

- They agree on a time by `invite("dance_...")` (`brain/invitations.py`). From then on each keeps to it by its own clock (`CLOCK_MONOTONIC_RAW`); nothing is sent during the dance. A few ms apart cannot be seen.
- One timeline for both, in beats. A part says how far to turn **towards the partner**, and `frames()` mirrors it by where the lamp stands. Left and right are as the audience sees them;
  `/var/lib/lite-brain/duet.json` tells each lamp its side, no index can.
- `role(index, num_participants)` says who does what. More than two dance in pairs. Only the first pair speaks, only the one who invites plays the song.
- Give them something to do with each other: take turns showing off, lean in and lean back, answer a line, make peace.
- At the end both turn slightly to the audience to bow. Get this right on paper first: it is the picture people remember, and it has been mirrored wrongly before.
- If the one who leads stops, all stop. Nobody dances on alone.

## Wiring a new show

For `dance_<name>`; look for `dance_529` (one lamp) or `dance_duet` (two) in each file:

1. `demo/dance.py` or `demo/duet.py`: the moves, and a way to start it by name. `dance.py` knows only the 529 so far.
2. `brain/actions.py`, `SHOWS`: its name and its song. `length()` and `ready()` hold for shows of up to 40 s.
3. `brain/dances.py`: `api()` and a function with a description, for one that can be danced alone; in `perform()` the program and its arguments. Everything that is not `dance_duet` runs `dance.py` there,
   as the 529: a third show needs its own case. `version()` compares only `dance.py` and `duet.py` between lamps: add any new file.
4. `brain/prompt.py`, "Dances with a song": what it is, how long, and the words people use for it. Keep it short and general; the small model reads it on every turn. "With music" and "Christmas" are taken, so say which one they mean now.
5. `brain/rehearse.py`: a few requests that should start it, and one or two close ones that should not. `brain/test_wrong.py`, `brain/test_invitations.py`: as for the others.
6. `demo/run`: its name. README, "Dances, and two lamps together".

Then:

```bash
(cd brain && for t in test_*.py; do python3 -W ignore -m unittest ${t%.py} & done; wait)     # side by side
python3 brain/rehearse.py 3               # the real model, no lamp moves; needs .env
demo/sync                                 # moves, songs and lines to every lamp, compared file by file
scripts/deploy lite-brain                 # the brain's part; for each further lamp: LAMP=<name> scripts/deploy lite-brain
```

`demo/sync` and `scripts/deploy` do different halves, and a lamp with only one of them says no, or does not know the dance.
