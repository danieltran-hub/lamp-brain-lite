# The body

## Joints

Degrees from standing. In `robot.move` use the words on the left; in frames the order is `[nod, tilt, turn, shoulder, elbow]`, in counts (11.38 a degree).

| In a pose | What it does | From, to | At most, counts/s |
|---|---|---|---|
| `nod`, `up`, `down` | the head up and down | -110, 28 | 900 |
| `tilt`, `head_left`, `head_right` | **turns** the head on its neck, left and right. It does not tilt it | -110, 98 | 1300 |
| `turn`, `left`, `right` | the base: the whole lamp turns. This is its "hips" | -105, 105 | 1000 |
| `shoulder` | the lower arm, + up | -30, 24 | 800 |
| `elbow` | the upper arm, + up | -45, 70 | 800 |

`motion._frame()` turns degrees into counts, with the right signs (`nod` is reversed). Standing, the camera looks some 8 degrees down.
The ends in the table are never all free at once: the reach map (`deploy/reach/lamp-*.json`) decides, and each lamp has its own.

## From a dancer to a lamp

| The dancer | The lamp |
|---|---|
| hips left and right | `turn`, 7 to 14 degrees, a side a beat |
| head thrown the other way | `tilt` against `turn`, almost twice as wide |
| face stays to the front while the hips go | `tilt` exactly against `turn` (the rhythm `hips`) |
| bouncing knees | `elbow` 3 to 9, a little `shoulder` with it for balance |
| dropping low, melting | shoulder -20, elbow -28, nod 12 |
| jumping up at the drop | sink a beat before, then `RISEN`; without the sink it does not read as a jump |
| leaning in, leaning back | both arm joints together, `NEAR`, `BACK`, `LEANT` in `demo/duet.py` |
| bow | `droop`, slowly, held a moment |
| looking over the shoulder | `aside_left`, `aside_right` |

A pose must be readable from across the room by its outline alone, as with Pixar's lamp. Big and slow for the outline, small and quick for the rhythm.

## What the body refuses

- A move under 1.5 s or over 10 s, or one that does not begin and end at zero. `robot.move` cuts long ones into parts by itself.
- Anything over the speeds above, or off the reach map. Leave 2 degrees: the body adds a little of its own to each move.
- What would tip the lamp. Leaning far with a quick swing on top is the usual cause; 22 mm in check.py is where it begins.
- More than 64 **names** of moves until it restarts, whoever sent them. Always use `brain-1` to `brain-8` again, in test scripts too. A lamp has stopped moving altogether because of this.
- A joint more than 13 degrees behind for 0.2 s: the move is dropped half way. It is nearly always the head, in wide and quick swings.
  Make the swing smaller before you make it slower: small and quick looks livelier than wide and late.
- A hand on it. Then it lets go, and that part is lost.

## Timing

- The body is about 0.15 s behind what it is told (`LAG`): send a part that much earlier.
- A swing is widest half a beat after it begins. For the hip to be out **on** the beat, begin half a beat before.
- Folded at rest it needs about 7 s to get up. Left alone for 90 s it folds again, so `stay()` in `demo/duet.py` keeps it up with a move too small to see.
- Two layers add up. When the outline is moving quickly the rhythm must get smaller: `_room()` in `demo/duet.py` and `_blended()` in `brain/motion.py` do that.
  A sudden change in how wide the hips go is a jump for the head, so let the width grow and shrink over a beat.
