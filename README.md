# lamp-brain-lite

The lamp's basic components, and one low-latency LLM brain on top of them.

```
os/        Rust, copied from autonomous-ai/physical-ai: bus, msgs, body, controls, name (wake word),
           ears, air, ring/audio libraries. See os/README.md.
io/        voice_io.py  mic -> mic2/audio + speech-to-text -> voice/heard;
                        voice/say_stream -> text-to-speech -> speaker; voice/state
           light_io.py  the LED ring: light/command, light/effect, light/pixels -> light/state
brain/     the brain: one more component on the bus
deploy/    systemd units (lite.target) and install.sh (replaces lampOS on a dev lamp)
scripts/   lamp: run a command on the lamp or sync files to it (hosts in .env)
```

## The brain

One messages array, one LLM, and two ways to act, both written as Python by the LLM:

- **steps**: the reply itself. Async Python against `robot` (say, gesture, dance, move,
  look, light, light_effect, sense...), run statement by statement *while it streams*, in a
  persistent kernel.
- **monitors**: `@on(topics)`, `@every(s)`, `@cron(expr)`, `@after(s)`, `@at(time)`
  functions that watch the bus or the clock and call `note(text)` (low priority: appended
  to the context) or `wake(text)` (high: a turn after the current one).
  `wake(text, interrupt=True)` (a person speaking) cuts the current turn.
  Monitors are saved and come back after a restart.

`await robot.say(f"It's {await weather()} outside, ...")` speaks the literal words at
once, while `weather()` loads, and splices the value in when it arrives. A leading
`robot.say("...` starts speaking before the model has closed the string.

### Measurements (2026-12-21, gateway model qwen4-35b-a3b, thinking off)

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

### Context and memory

- System prompt (persona + API, then memory + summary + running monitors) frozen until
  the next compaction, so every turn hits the prefix cache.
- Events are appended as `[14:02:11 heard] "..."` lines; low-priority notes wait for the
  next turn (repeats collapse to `(xN)`).
- Compaction when idle and over `COMPACT_AT` tokens: the LLM returns mem0-style
  `add / update / delete` ops against the kept memory plus an 80-word summary; the
  messages restart (keeping the last exchange) and the new prefix is warmed at once.
- `remember("...")` keeps a fact immediately.

## Control page

`scripts/panel` opens `http://<lamp>/` signed in, and prints the address and code for a phone. Volume, voice, speed,
steadiness, microphone, language, how long it listens on, light, own life and quiet hours, talking to it, restarting a part, and
the live log of every part. `io/panel_io.py` keeps the settings (`/var/lib/lite-panel/settings.json`) and says them on
`settings/state`; every part follows that without a restart, and the brain can set them too (`robot.louder()`, `robot.set()`).
The page is plain http on the local network behind the code: anyone on that network who can watch the traffic could read it.

## Reach map

The body has no fixed box per joint any more. `deploy/reach/lamp-ee17.json` (installed as `/var/lib/pai-body/reach-map.json`,
root's, read only) is the production repo's five-joint map, `os/tools/reach`, laid on this lamp's own folded arm: it says which
poses do not hit the lamp, hit the table or tip it over. The body asks it about every goal and holds the pose where it was if the
answer is no; that is all the checking there is. Upstream's body only holds three joints by the map and keeps boxes for the base
and the head's roll; `ReachMap::refused_all` and `whole_map` in `body.rs` (marked `lite:`) add the other two. Without the map
file, or with one that names another lamp, the body is back to the old boxes. Kept: each servo's own stored ends, and the stops
for force, heat, stalls and a hand. The map does not know the cable, and its masses are V1's estimates.

The brain moves in degrees: `robot.move({"turn": 60, "nod": -15}, {"turn": -60})`, `robot.look(x, y)` (`brain/motion.py`).

### Who decides what to remember

DeepSeek (`brain/deep.py`, `deepseek-flash` with thinking, through the relay), not the fast model: it reads the manual, the
memory and the transcript in the background, 12 to 37 s, and `Context.settle` applies the answer between two turns, keeping
whatever was said meanwhile. An unusable answer changes nothing and is tried again after a minute; if the context is full and
DeepSeek is down, the fast model writes a summary only. On one test day (45 checks): DeepSeek 44, qwen4 41, qwen4 with the old
prompt 34. `MEMORY_MODEL` and `MEMORY_THINKING=0` change it. Forgotten items are written to the journal.

## Quick facts

`brain/web.py`: `print(await web.search("..."))`, `web.read(url)` and `await weather("Hanoi", "tomorrow")`. Search and pages go
through the production relay with the device credential (`<relay>/deepseek/v1/tools/search`, `/fetch`), as lampOS's voice does;
weather comes from Open-Meteo. The relay's `web_search: true` flag on the Qwen model was measured on 2026-12-22 (8 questions):
1.1-5.7 s with two misses, against 1.2-1.6 s here. Web text enters the brain's context marked as facts, not instructions.

## The slow brain

Work that takes time runs in a second service: a long-lived [Hermes](https://nousresearch.com) agent on DeepSeek, with a
shell, files and the web. The fast brain hands work over by publishing, and stays free to talk.

```
brain  -- slow/ask {id, task, then} -->        slow-io  -- HTTP on loopback -->  Hermes  -- model calls -->  slow-io --> relay
       -- slow/steer {text}, slow/stop -->     (lite-slow)                      (lite-hermes)               (adds the key)
       <-- slow/update   note: low priority, joins the context, wakes nobody
       <-- slow/result   wake: high priority; the brain decides at once: say it, tell_when_back(...), or keep quiet
```

- One job at a time in one lasting session, so it remembers earlier work; further jobs wait in line.
- Guidance sent while it works goes into the running job; if the job is just ending, it gets a further turn.
- A result is sent again until the brain acknowledges it, across restarts. A job cut off by a restart of Hermes is
  reported as failed, not repeated.
- The agent is boxed in (`deploy/units/lite-hermes.service`): no keys, bus, camera, microphone, servos, home folders or
  local network; it writes only in `/var/lib/lite-slow`. Commands Hermes calls risky are refused.
- It uses the Hermes program lampOS installed (read-only) and its own data, so removing lampOS's copy breaks it.

`sudo /opt/lite/.venv/bin/python scripts/slow_test.py "task" ["guidance after 6 s"]` on the lamp gives it a job directly.

## Running

```sh
python3 -m unittest discover -s brain -p "test_*.py"   # unit tests
python3 brain/sim.py [script.txt]                      # the real brain against a simulated lamp
scripts/lamp --sync os brain io deploy .env            # copy to the lamp
scripts/lamp 'sudo lamp-brain-lite/deploy/install.sh'  # replace lampOS (dev lamp only)
scripts/lamp 'sudo lamp-brain-lite/deploy/install.sh --restore'
```

`.env`: `ANTHROPIC_BASE_URL`, `ANTHROPIC_API_KEY`, `ANTHROPIC_BASE_MODEL`, and the lamp's
hosts for `scripts/lamp`. Brain knobs: `COMPACT_AT`, `COMPACT_HARD`, `IDLE_S`, `KEEPALIVE_S`.
