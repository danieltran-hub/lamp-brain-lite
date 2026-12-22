# os/ — the lamp's basic components

Copied from [autonomous-ai/physical-ai](https://github.com/autonomous-ai/physical-ai) `os/`
at the commit in `UPSTREAM`. Only the parts the lamp needs to sense and act are here.
The brain is not here: it is one more component on the bus (`../brain`).

| Component | Crate | Binary | Bus (main topics) |
|---|---|---|---|
| Bus | `bus`, `msgs`, `ipc` | — | `/run/pai-bus/<topic>/…` folders, datagram per reader |
| Shared helpers | `pai-env`, `turn-owner`, `local-time`, `robot-file`, `lean`, `keeper` (library only) | — | — |
| Move | `body` | `pai-body` | `body/joint_states`, `body/gesture`; commands on `mood.sock`, `gaze.sock` |
| Touch, button, privacy slide | `controls` | `pai-controls` | `controls/touch`, `controls/pet`, `controls/state` |
| Wake word | `name` | `pai-name` | reads `mic2/audio`; writes `name/heard`, `name/rising` |
| Room sound | `ears` | `pai-ears` | `ears/level`, `ears/sudden`, `ears/classes` |
| Air sensor | `air` | `pai-air` | `air/state` |
| Ring light (library) | `ring` | — | driven by whoever owns `light/command` |
| Mic/speaker I/O, echo cancel (library) | `audio` | `pai-audio` | — |
| End of turn (library) | `turn-end`, `turn-end-wire` | — | — |

## What was changed from upstream
- `keeper`: only `keep`, `notify`, `units` kept (part states + systemd notify for the body).
  The binary and the update/setup side are gone.
- `lean`: the tests and example that used `expression` are removed.
- Files that the crates `include_str!` from outside themselves are copied under the same
  relative paths (`deploy/`, `docs/`, `tools/`, `crates/setup/fixtures/`).

## Not copied (yet)
- `voice` (818k lines; it holds mic2, speaker, ring, speech-to-text, text-to-speech and
  the old brain). It is replaced by a new small `voice-io`, still to be written. Until
  then `pai-name` gets no `mic2/audio`.
- `camera`, `eyes`, `npu` (faces), and every brain/behaviour part: policy, world, mood,
  expression, memory, skills, tasks, cloud, update, setup.

## Build
Needs the Rust toolchain in `rust-toolchain.toml` and, on Linux, `libasound2-dev`,
`pkg-config`, `clang`.

```sh
cd os
cargo build --workspace
cargo test --workspace
```

## Naming on the device
The lamp now runs an older build with the old names (`lamp-*` binaries, `/run/lampos-bus`,
`lamp_msgs/…` types). These crates use the new names (`pai-*`, `/run/pai-bus`,
`pai_msgs/…`). `bus/src/compat.rs` maps old topic and type names to new ones, and
every binary takes `--bus-root`, so they may share the lamp's bus. That is not yet
tested on the device.
