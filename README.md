# lamp-brain-lite

**A fast brain that writes code as it thinks, and a slow one it can ask.**

A small brain for a robot desk lamp. Senses become events, events become turns, and each turn is Python that starts running
before the model has finished writing it. Work that takes time goes to a second brain, and its answer comes back as one more
event. It replaces lampOS on a dev lamp, on top of lampOS's own basic components.

```mermaid
flowchart TB
  subgraph S[Senses]
    direction TB
    V[voice-io<br/>speech to text]
    T[touch, sounds,<br/>wake word, air]
    C[camera-io<br/>last 8 s, in memory]
    L[life<br/>mood, presence,<br/>free moments]
  end
  S --> M[Monitors: small Python functions<br/>on topics, timers and cron]
  M -- "urgent: cuts in · high: next turn · low: a note" --> X[(Context<br/>one messages array)]
  X --> B{{Fast LLM<br/>qwen4-35b-a3b, thinking off}}
  D[Idle: remember<br/>DeepSeek picks facts] <--> X
  B -- "Python, streamed" --> R[Step runner: runs each line<br/>once it is whole, speech even sooner]
  R -- "results, pictures" --> X
  R -- "new monitors" --> M
  R --> A[Voice, body, light]
  R <--> W[Look up<br/>web, weather]
  R -- "ask, steer, stop" --> H[Slow brain<br/>Hermes agent on DeepSeek]
  H -- "progress: low<br/>result: high" --> M
```

*Urgent* is a person speaking, and it stops the lamp mid-sentence; the next turn is told which lines of the last one never ran.
*High* waits for the current turn to end, unless the lamp is only doing something of its own. *Low* adds a line for next time.

The same design as a page, with both prompts in full: [docs/design.html](docs/design.html) (download it to view).

## Two ways to act

Both are Python written by a model.

- **Steps** are the reply itself: async code against `robot` (say, gesture, dance, move, look, see, light, ...), run statement by
  statement while it streams, in a kernel that lives on between turns.
- **Monitors** are functions it leaves running: `@on(topics)`, `@every(s)`, `@cron(expr)`, `@after(s)`, `@at(time)`, `@background(note)`. They call
  `note(text)` (low) or `wake(text)` (high). They are saved and come back after a restart.
  The fast model writes only timers. What watches a topic it asks for in words (see below).

```python
await robot.say(f"It's {await weather()} outside, so take a jacket.")
```

The lamp says the literal words at once, while `weather()` loads, and splices the value in when it arrives.

## How fast it is

```mermaid
sequenceDiagram
  participant P as Person
  participant V as voice-io
  participant B as Fast LLM
  participant R as Step runner
  P->>V: "What's the weather like?"
  V->>B: heard (urgent)
  B-->>R: robot.say(f"It's {await ...
  R->>V: "It's"
  V->>P: starts speaking
  B-->>R: ... weather()} outside.")
  R->>R: weather() loads meanwhile
  R->>V: "28 degrees and cloudy outside."
  V->>P: goes on in the same breath
```

One real turn on the lamp, 22 December 2026. The model answers in 0.3 s; making the first sound takes twice as long, so speech
synthesis is now the bigger wait.

| What | After the words are transcribed |
|---|---|
| Event reaches the LLM | under 1 ms |
| First token of code | 304 ms |
| First words sent to speech | 306 ms |
| First sound | about 893 ms |

A long answer is said in parts of one or two sentences with a movement each; the next part is prepared while the last one
plays. If the words still outlast the movement, the head makes small turns until they end.

## Watching is written slowly and tried first

"Say hello when someone arrives" looks easy, but `life/state` is said again every second: the fast model's own version would have
said hello 1,801 times in half an hour. So it only passes the wish on:

```python
watch("When someone arrives after being away: greeting gesture and say 'Hello!'.")
```

```mermaid
flowchart TB
  W["watch(wish in words)"] --> D[DeepSeek writes the monitor<br/>and stories it must pass]
  D --> T{Trial on a clock that jumps:<br/>30 unchanged minutes, then the stories}
  T -- "wrong: what happened" --> D
  T -- right --> L[It goes live, the brain gets a note]
  T -- "wrong three times, or no topic can tell" --> N[The brain says it does not work]
```

`brain/watch.py` asks, `brain/trial.py` tries, in a process of its own so that a loop without end hangs nothing. If DeepSeek does not
answer, the fast model writes it, under the same trial. Ten wishes, twice each, judged by stories the writer
had not seen (`brain/rehearse_watch.py`):

| Written by | Right | Time, median |
|---|---|---|
| DeepSeek Flash, thinking | 20 of 20 | 26 s (2 to 70 s) |
| qwen4, the stand-in | 14 of 20 | 2 s (1 to 11 s) |

## Three speeds of thinking

The fast model answers people. Anything it cannot know or do in one breath goes elsewhere, and it stays free to talk meanwhile.

| | How long | What |
|---|---|---|
| **Answer now** | first code in about 0.3 s | qwen4-35b-a3b, self-hosted. Talk, moves, light, reminders. A person can always cut in. |
| **Look it up** | 1.2 to 1.6 s | `web.search()` and `web.read()` through the relay, `weather()` from Open-Meteo. It says "let me check" first. Web text is marked as facts, never as instructions. |
| **Hand it over** | 10 s to many minutes | `slow.ask()` to a long-lived [Hermes](https://nousresearch.com) agent on DeepSeek, for research, code, comparisons and plans. |

## What the fast LLM receives each turn

Ordered for caching: whatever changes least comes first, and nothing above the last block is rewritten between compactions.

1. **System block 1**, about 5,600 tokens, frozen: persona, how to reply, own-time rules, the `robot` API, monitors, topics.
2. **System block 2**, frozen until the next compaction: numbered memories, a summary of at most 80 words, every live monitor.
3. **Messages**, only ever appended: event lines from the lamp, and the code it ran.
4. **The newest message**, the only new part: waiting notes, the event, then camera frames, sent once and never stored.

```
user       [12:51:02 heard] "what am I doing right now?"
assistant  robot.say("Let me take a peek!"); await robot.see(3)
user       [12:51:03 result] you looked: 6 pictures, oldest first          + 6 images
assistant  await robot.say("You are stretching your arm up towards the ceiling.")
           robot.gesture("curious")
```

It also gets free moments of its own, when nobody asks:

```
user       [12:53:32 moment] a free moment: someone just came into view after a while away.   + 4 images
assistant  robot.light(colour="warm", level=4)
           robot.gesture("greeting")
           await robot.say("Welcome back.")
```

Separate frames beat one tiled picture (30 drawn scenes per format; tiling sometimes turned leaving into waving):

| Format | Right |
|---|---|
| 6 separate frames, 588 tokens | 30 of 30 |
| 9 separate frames, 834 tokens | 30 of 30 |
| 9 tiled 3 by 3, 766 tokens | 29 of 30 |
| 6 tiled 3 by 2, 556 tokens | 27 of 30 |
| 4 tiled 2 by 2, 406 tokens | 26 of 30 |

## The two brains only exchange messages

The fast brain publishes a job and gets on with its life. Progress never gets a turn. A result gets the next one, and the fast
brain decides what to do with it: say it if someone is there, `tell_when_back()` if nobody is, nothing if asked to keep quiet.

```mermaid
sequenceDiagram
  participant P as Person
  participant F as Fast brain
  participant S as Slow brain
  P->>F: "Find me a quiet desk fan."
  F->>P: "On it, I'll tell you."
  F->>S: slow/ask
  S-->>F: slow/update (low: a note)
  P->>F: "Under 50 dollars, please."
  F->>S: slow/steer
  S-->>F: slow/update (low: a note)
  S->>F: slow/result (high: a turn now)
  F->>S: slow/ack
  alt someone is there
    F->>P: says it in one to three sentences
  else nobody is there
    F->>F: tell_when_back()
  else asked to keep quiet
    F->>F: nothing
  end
```

| Topic | From | What it does |
|---|---|---|
| `slow/ask` | fast | The job, and a note to itself: who asked, speak or keep quiet |
| `slow/steer` | fast | New guidance, taken into the job while it runs |
| `slow/stop` | fast | Cancel |
| `slow/update` | slow | **Low.** One line in the context, no turn |
| `slow/result` | slow | **High.** Wakes the fast brain; sent again until acknowledged |

One job runs at a time, in one lasting session, for 60 minutes at most. A job cut off by a restart is reported as failed, never
repeated. The agent is boxed in (`deploy/units/lite-hermes.service`): no keys, bus, camera, microphone, motors, home folders or
local network, and commands Hermes calls risky are refused. It uses the Hermes program lampOS installed, so removing that breaks it.

## DeepSeek decides what to remember

Memory is picked while the lamp is idle, its context is over 6,000 tokens and there is some conversation to shrink, by DeepSeek with thinking and not by the fast model,
in the background, so nobody waits. What is said meanwhile is kept word for word. If the answer is unusable, nothing changes and
it tries again ten minutes later.

```mermaid
flowchart LR
  I[Idle, and context<br/>over 6,000 tokens] --> D[DeepSeek reads the manual,<br/>the memories and the talk]
  D --> Q{Usable answer?}
  Q -- no --> K[Keep everything,<br/>try again in ten minutes]
  K --> D
  Q -- yes --> O[Add, update, delete memories;<br/>write a short summary]
  O --> N[New context: memories, summary,<br/>and what was said meanwhile]
```

One made-up day with traps, three runs per setup, 45 checks:

| Setup | Right |
|---|---|
| DeepSeek Flash, thinking, new prompt | 44 of 45, 18 to 22 s |
| qwen4, new prompt | 41 of 45, about 2 s |
| qwen4, old prompt | 34 of 45, about 2 s |

## Reach map

The body has no fixed box per joint any more. `deploy/reach/lamp-ee17.json` (installed as `/var/lib/pai-body/reach-map.json`,
root's, read only) is the production repo's five-joint map, `os/tools/reach`, laid on this lamp's own folded arm: it says which
poses do not hit the lamp, hit the table or tip it over. The body asks it about every goal and holds the pose where it was if the
answer is no; that is all the checking there is. Upstream's body only holds three joints by the map and keeps boxes for the base
and the head's roll; `ReachMap::refused_all` and `whole_map` in `body.rs` (marked `lite:`) add the other two. Without the map
file, or with one that names another lamp, the body is back to the old boxes. Kept: each servo's own stored ends, and the stops
for force, heat, stalls and a hand. The map does not know the cable, and its masses are V1's estimates.

```mermaid
flowchart LR
  G[A goal for all five joints] --> T{Does this move tip<br/>the lamp over?}
  T -- yes --> X[Dropped whole]
  T -- no --> P{Arm and head pose<br/>on the map?}
  P -- no --> H[Hold the pose<br/>where it was]
  P -- yes --> Y{Base turn and head roll<br/>on the map there?}
  Y -- no --> Z[Hold those two,<br/>move the rest]
  Y -- yes --> W[Send to the servos]
  H --> W
  Z --> W
```

The brain moves in degrees: `robot.move({"turn": 60, "nod": -15}, {"turn": -60})`, `robot.look(x, y)` (`brain/motion.py`).

A move has two layers, mixed freely:

- **Where the body goes:** degrees, or a named pose: tall, proud, peek, peer, crouch, small, droop, recoil, aside_left, aside_right, stand.
- **What it does on the way and once there:** `"with"` hips, head, nod, bounce or sway, one or several; `"beat"` is the seconds a swing takes.

```python
robot.move({"pose": "crouch", "with": "bounce", "hold": 1}, {"pose": "tall", "with": ["hips", "head"]})
```

Where both together would be too fast for a joint, the swings get smaller. Moves longer than ten seconds go in parts, and words said after
a move wait until it begins. In its free moments the lamp uses this as a mime: one thought, no words, no light.
Each feeling in `life/state` has its own poses and rhythms (`MOODS` in `brain/motion.py`), which the `moment` monitor names when it wakes the
brain, and `energy` sets the speed, from half to 1.3 times. What a person asks for goes at its usual speed.
`scripts/poses_test.py` plays the poses slowly on a real lamp and compares the joints with what was asked.

The production tool also computes the full five-joint map (`map5.npz`, never committed). The file here is its export, which judges the
base's turn and the head's tilt each with the other straight. What that leaves out can only be the shade against the base with both
turned, so it was computed from the CAD for all 4.0 million poses this map allows: 17.9 mm at the closest, against 18.0 mm with one of
them straight. Of 1.3 million poses between the grid points, the map allows none under 8 mm. A bigger file would add nothing.

**On the lamp, 22 December 2026:** installed. Every joint was moved alone to its end, and base, tilt and nod together.

| Joint | Reached, in degrees from standing | Stopped by |
|---|---|---|
| Base turn | 103 right, 96 left | as far as asked (just inside the servo end); the map |
| Head tilt | 95 and 106 | as far as asked (just inside the servo end) |
| Head nod | 22 up, 70 down | not tried higher; the map |
| Shoulder | 18 up, 24 down | the map (tipping) |
| Elbow | 58 and 40 | the map (tipping) |

Effort stayed at a third of the servo's scale or less, and nothing warmed up.

## Control page

`scripts/panel` opens `http://<lamp>/` signed in, and prints the address and code for a phone. Volume, voice, speed,
steadiness,
microphone, language, how long it listens on, light, own life and quiet hours, talking to it, restarting a part, and
the live log of every part. At the top it shows what the lamp is doing: the watches and timers
people asked for (in their own words, with when each last acted, its errors and its code), those being written, and what
the slow brain is working on now. `io/panel_io.py` keeps the settings (`/var/lib/lite-panel/settings.json`) and says them on
`settings/state`; every part follows that without a restart, and the brain can set them too (`robot.louder()`, `robot.set()`).
The page is plain http on the local network behind the code: anyone on that network who can watch the traffic could read it.

## Limits enforced in code, not in the prompt

**For people**
- Unprompted remarks: none unless allowed on the control page; then only with someone there, and never 22:00 to 07:00.
- The microphone closes after 8 to 10 s of silence, and after 20 s whatever happens.
- The privacy slide shuts the camera and clears its frames.
- "Stop moving by yourself" is remembered across restarts.
- Once a night, in the quiet hours and with nobody there, the body service is restarted (`brain/nightly.py`): it keeps every move it was
  sent in memory, and refuses new ones when that is full. The arm goes down and stands up again by itself.

**For the model**
- No cap on calls: a free moment comes every 30 to 90 s with company, every 2 to 5 minutes alone, none in the quiet hours.
- What was printed or went wrong wakes the brain again, ten times in a row at most. In such a turn a line that already ran for
  the same event is not run again, so a reply that copies itself does nothing.
- A monitor that acts more than 6 times in a minute on the same news, or 20 times on new news, is stopped, and goes back to the
  slow model with what happened.
- The monitor that hears people cannot be stopped; stopping a name that does not exist is an error.
- Effects, colours, lengths and moves are checked before they are sent; what is refused comes back to the brain as an error.

**Known risk:** the fast brain's code runs as root on the lamp, and web text reaches it. Fine for a dev lamp, not for more.

## What is where

```
os/        Rust, copied from autonomous-ai/physical-ai (Apache-2.0): bus, body, controls, wake word, ears, air. See os/README.md
io/        Python components: voice, light, camera, life, messages between lamps, the slow brain's bridge, the control page
brain/     the brain: one more component on the bus
deploy/    systemd units, install.sh (replaces lampOS on a dev lamp), Hermes' settings, reach maps
sim/       a lamp without the hardware, for this computer
scripts/   sim: start it; lamp: run a command on the lamp or sync to it; deploy: update it in a quiet moment; logs, say, panel, slow_test.py
docs/      the design page (build_design.py fills the prompts in from the code)
```

## Running

```sh
python3 -m unittest discover -s brain -p "test_*.py"   # unit tests
scripts/sim                                            # a simulated lamp with its control page, see below
python3 brain/sim.py [script.txt]                      # the same without a page: a script of events, printed
python3 brain/rehearse.py 3                            # 30 real requests to the real model; nothing moves
scripts/deploy lite-brain lite-voice                   # update brain/ and io/, restart these between conversations
scripts/lamp --sync os brain io deploy .env            # copy to the lamp
scripts/lamp 'sudo lamp-brain-lite/deploy/install.sh'  # replace lampOS (dev lamp only)
scripts/lamp 'sudo lamp-brain-lite/deploy/install.sh --restore'
```

`.env`: `ANTHROPIC_BASE_URL`, `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_MODEL`, and the lamp's
hosts for `scripts/lamp`. Brain knobs: `COMPACT_AT`, `COMPACT_HARD`, `IDLE_S`, `KEEPALIVE_S`.

Copy `.env.example` to `.env` first. On the lamp, `sudo /opt/lite/.venv/bin/python scripts/slow_test.py "task"` gives the slow brain a job directly.

### What is running

Above the log, the control page shows the newest reply's code with the line it is at, and any loop the code left running beside
it (`asyncio.create_task`), with a Stop button.

What is meant to go on, the brain writes as `@background("what it does, until when")`: a monitor that is one long function.
It is listed with its note, saved, started again after a restart, and ended by `stop("its_name")`.

A task made without it is kept much like a monitor (`brain/running.py`), however the code made it: it has its function's name, the brain is
told of it and can `stop("its_name")`, starting the same again replaces it, the brain hears when it breaks, and at most 5 stay.
A person speaking cuts the reply, not these tasks. A restart of the brain ends them: what should last is a monitor.
Threads are not seen, and a loop that never pauses still holds up the whole brain.

### Measuring a prompt or a model

`brain/bench/` puts requests to the real brain with a pretend body and checks what it did: 54 requests written before the prompt they
were to judge, 19 familiar ones, 49 more kept fresh (`SET=b`), and 30 lines of plain talk (`SET=c`) to read or judge.

```sh
SET=b python3 brain/bench/bench.py /tmp/out.jsonl 3 12 - brain/bench/prompt_combined.py -@ds   # own prompt, another, DeepSeek flash
python3 brain/bench/bench.py report /tmp/out.jsonl
```

Measured on 22 December 2026, from a desk and not from a lamp:

| | qwen4 | DeepSeek flash |
|---|---|---|
| Did what was asked (combined prompt) | 298 of 342 | 308 of 342 |
| Talk good enough to say aloud (30 lines, one blind judge) | 21 | 29 |
| First words, 1 / 25 / 50 requests at the same moment | 0.5 / 0.7 / 1.6 s | 1.0 / 1.0 / 1.0 s |

Both miss "less bright" and "halve your volume": the brain is not told its own present state.

`brain/bench/clients.py` lets a hundred invented people (`clients.json`: 52 cities, half of them not speaking English) talk with a lamp
each. DeepSeek plays and judges them, qwen4 answers in the real brain code. It takes a few thousand requests of the relay's daily limit.

```sh
python3 brain/bench/clients.py run /tmp/talks.jsonl - 100 20     # the brain's own prompt, 100 people, 20 at once
python3 brain/bench/clients.py judge /tmp/talks.jsonl && python3 brain/bench/clients.py report /tmp/talks.jsonl
```

First run, 23 December 2026: 68% of 751 requests fully done, 21% partly, 3.0 of 5 overall. Most often wrong: promising music or sounds it
cannot make, clock times worked out in seconds, "tomorrow at seven" kept as every day, and Hanoi for a city nobody had named (since mended).

`python3 brain/bench/mime.py` gives ten pretend lamps five free moments each and prints what they would play.

### Dances, and two lamps together

`demo/run 529` and `demo/run battle` play a show; asked aloud, the brain calls `dance_529()`, or `invite("dance_duet")`, the battle for two lamps.
Tracks that are not ours are not in this repository: they go in `demo/private/`, which git ignores.

For more than one lamp a lamp **invites** the others to an action, or a set of them, at a certain time; code answers, not the model (`brain/invitations.py`):

```mermaid
sequenceDiagram
  participant A as Lamp that invites, index 0
  participant B as Every other lamp
  A->>B: invite: code 5e37a813, what to do, at 15:00:00
  B->>A: yes to 5e37a813, or no and why
  A->>B: at once: lamp-1a2b has index 1 (the next yes: 2, ...)
  Note over A,B: each has it on its own schedule
  Note over A,B: 15:00:00: each does it, by its own clock
  A-->>B: stop: it is off, or it breaks off
```

```python
await invite({"light": "red", "gesture": "happy", "say": "Merry Christmas!"})   # as soon as they can
await invite({"light": "blue"}, at="15:00")
await invite("dance_529", to="lamp-1a2b")
call_off()                                                                       # what has not begun
```

Actions are data, not code: say, light, gesture, dance, move, and the shows `dance_529` and `dance_duet` (`brain/actions.py`). Words are fetched ahead of time and held until the
moment, for the speech service never takes the same time twice. A lamp says no if it has something else then, in its quiet hours, when its steps are another version, when
the network does not set its clock, or to a show when it was asked to keep still; from a set it then leaves out the moves. Who gets no index stays out. If both ask at once, the lower
code stays. A schedule is lost when the brain restarts.

An action can ask by its code for its index and num_participants; without a code it is done alone, as index 0 of 1. In the battle, `role(index, num_participants)` in `demo/duet.py`
makes pairs, 0 with 1, 2 with 3; only the first pair speaks. Which way to turn no index can tell: `/var/lib/lite-brain/duet.json` says where a lamp stands as you look at it,
`{"side": "left"}`. In the 529 all dance the same, and the one who invites plays the song.
Leave two lamp-lengths between them: they cannot sense each other.

`demo/sync` puts the same dances on every lamp and compares each file. For another lamp than the one in `.env`: `LAMP=75c9 scripts/deploy lite-brain`.

### Messages between lamps

Every lamp hears every other one on its network, with nothing to set up. `tell_lamps("Lunch is ready")` sends a short text (400 characters at
most) to all of them, `tell_lamps("Good morning!", to="lamp-1a2b")` to that one, and gives back who has it. What others send comes in by the
built-in monitor `other_lamps`. Other parts use the bus: `lamps/send`, `lamps/sent`, `lamps/heard`. With `data` beside the text a message is for the lamps' code and wakes no brain: `lamps/signal`.

There is one channel: a message for one lamp goes to all of them too, with the name on it, and the monitor of every other lamp skips it. So a name
is an address, not a secret.

`io/lamps_io.py` says each message five times as a UDP broadcast on port 7756, and directly to lamps it knows that have not confirmed it.
Limits, all in code:

- Lamps answering each other come to an end: the fourth message in a row without a person speaking is only a note, and wakes nobody.
- A lamp sends at most 6 messages a minute, and is woken by at most 6. In the quiet hours all of them are notes.
- **Nothing is signed or secret:** anyone on the network can read the messages, and send some under any name. The text reaches the brain on
  one line, marked as from a lamp and not a person, but the brain still runs the code it writes as root. Use it on a network you trust.

Simulated lamps hear only each other: start a second one with `PANEL_PORT=8721 scripts/sim --fresh`.

### Without a lamp

`scripts/sim` runs the lamp on this computer and opens its control page, with the lamp drawn on it. `--fresh` starts it
with nothing remembered; otherwise its memory and monitors are kept in `sim/state/`. It needs only Python 3.12 and `.env`.

| Real | Simulated |
|---|---|
| brain, monitors, memory, life, light effects, control page, the bus and its topics | voice: you type; the page shows the words and can speak them |
| gestures: the body's own recordings | the body: no reach map, no tipping over, no servo limits |
| DeepSeek and web search, if the relay's key is in `.relay-key` (else the fast model, no web) | the slow brain: DeepSeek with web search and pages in place of Hermes, without files or code |
| | touch, claps, pushes, loudness, temperature, slide, someone being there: buttons on the page |
| | camera: none, or the `.jpg` files in `SIM_FRAMES=folder` |

The brain runs code its model writes. On a Mac it is kept in a sandbox: it can write only to its own state, and in the home
folder read only this project and Python. It can still use the network, and read `.env`.

## Measurements (2026-12-21, gateway model qwen4-35b-a3b, thinking off)

| what | measured | consequence |
|---|---|---|
| tool_use streaming | the gateway sends a tool call's JSON in one piece (~600 ms) | the brain writes code as **text**: first token ~200-300 ms |
| TLS connect from the lamp | first token 1.2 s on a new connection, ~0.2 s on a kept one | one kept-alive connection; a spare opened when one is dropped |
| idle connection | still open after 4 min | keep-alive ping every 2 min while idle |
| prompt prefix cache | 15k tokens: 1.7 s cold, 0.4 s warm; append-only turns ~0.42 s; changing an early message 1.4 s | context is append-only; the system prompt is frozen between compactions |
| context size (cold) | 2k 0.58 s, 8k 0.8 s, 20k 1.2 s | compact at 6k tokens when idle (hard limit 14k) |
| prefill | not supported (empty reply) | stop sequence on the closing code fence instead |
| simulated turns | event to first spoken words 210-260 ms when the reply starts with say | |
| TTS relay | cold connect 2.3 s, first audio 0.47 s after text | voice-io keeps one TTS socket open ahead |
| STT relay | connect 0.77 s, endpointing 300 ms | connect on the wake word, mic frames buffered meanwhile |

Estimated end of speech to first audio: ~0.3 s endpointing + ~0.1 s final transcript +
~0.25 s brain + ~0.47 s TTS = ~1.1 s (the lampOS voice measured 4.2 s p50).
