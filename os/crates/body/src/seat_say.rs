//! What a lamp the strain guard seated says, once (#7281, `docs/body.md`,
//! "The strain guard"): as it is seated, one fixed line through the voice's
//! say service (its `voice/say` bus action, [`ask_on_bus`]; `"exact": true`, so the voice
//! says it in the owner's language from `language::FIXED_LINES`). The line
//! is true: [`RESTS`] only when it will stand again by itself
//! (`Glimpse::seat_rests`), [`WAITS`] when it waits for a touch. Never in
//! the lamp's quiet hours, where the seated pose says it; the say service
//! itself refuses it while privacy-muted or paused. Nothing more is said
//! until it stands.

/// Said as a hot seat begins that will end by itself once cool.
pub const RESTS: &str = "I'm a bit warm, so I'll rest a little while.";
/// Said as a seat begins that waits for a person.
pub const WAITS: &str = "I need a rest. Hold my head a second when you'd like me up.";
/// The voice's say service, as the first stand asks it (`first_stand`).
pub const SOCKET: &str = "/run/pai-say/say.sock";
const SKILL: &str = "body_seat";
const PRIORITY: u8 = 5;
const EXPIRES_MS: u64 = 120_000;

/// Whether the lamp was seated on the last glimpse.
#[derive(Debug, Default)]
pub struct SeatSay {
    was: bool,
}

impl SeatSay {
    /// One glimpse: `seated`, whether its seat `rests` (ends by itself), and
    /// whether it is the lamp's quiet hours, asked only as a seat begins.
    /// The line to say, only on the glimpse it is seated, and not in quiet
    /// hours.
    pub fn step(
        &mut self,
        seated: bool,
        rests: bool,
        quiet: impl FnOnce() -> bool,
    ) -> Option<&'static str> {
        let began = seated && !self.was;
        self.was = seated;
        (began && !quiet()).then_some(if rests { RESTS } else { WAITS })
    }
}

/// The say ask for `line`, one JSON line.
fn ask_line(line: &str) -> String {
    serde_json::json!({"skill": SKILL, "text": line, "exact": true,
        "priority": PRIORITY, "expires_in_ms": EXPIRES_MS})
    .to_string()
}

/// Asks the say service at `socket` for `line` on a thread of its own, so
/// the body's step never waits on it, and writes its outcome to the
/// journal.
#[cfg(unix)]
pub fn ask(socket: &std::path::Path, line: &'static str) {
    use std::io::{BufRead, BufReader, Write};
    let socket = socket.to_owned();
    std::thread::spawn(move || {
        let said = (|| {
            let mut stream = std::os::unix::net::UnixStream::connect(&socket)?;
            stream.write_all(format!("{}\n", ask_line(line)).as_bytes())?;
            for answer in BufReader::new(stream).lines() {
                let value: serde_json::Value =
                    serde_json::from_str(&answer?).unwrap_or(serde_json::Value::Null);
                if let Some(outcome) = value["outcome"].as_str() {
                    return Ok(match value["why"].as_str() {
                        Some(why) => format!("{outcome} ({why})"),
                        None => outcome.to_owned(),
                    });
                }
            }
            Ok::<_, std::io::Error>("no outcome".to_owned())
        })();
        match said {
            Ok(outcome) => eprintln!("pai-body: seated, said \"{line}\": {outcome}"),
            Err(error) => eprintln!("pai-body: seated, \"{line}\" not said: {error}"),
        }
    });
}

/// The voice's say action on the bus (`voice/say`, its private goal
/// service), which takes `pai-body.service` as `pai`: the line's way since
/// the bus program data goal (the PM's 09:45 on the Queue). The socket's
/// [`ask`] stays, unused by the body, until `say.sock`'s last caller moves.
pub const SAY_ACTION: &str = "voice/say";
const SAY_STEM: &str = "pai_msgs/Say";
/// How this part names itself on the bus.
const SAY_SOURCE: &str = "body";
/// How long the goal service may take to answer.
const SAY_CALL_WAIT: std::time::Duration = std::time::Duration::from_secs(5);

/// Asks the voice's say action for `line` on a thread of its own, so the
/// body's step never waits on it, and writes its outcome to the journal, as
/// [`ask`] did on the socket.
pub fn ask_on_bus(line: &'static str) {
    std::thread::spawn(move || {
        let said = pai_bus::Bus::from_environment()
            .map_err(|error| format!("no bus: {error}"))
            .and_then(|bus| said_on_bus(&bus, line));
        match said {
            Ok(outcome) => eprintln!("pai-body: seated, said \"{line}\": {outcome}"),
            Err(error) => eprintln!("pai-body: seated, \"{line}\" not said: {error}"),
        }
    });
}

/// `line` asked as a goal on `bus`'s say action, waited on to its end: the
/// result's `outcome` (`spoken`, `refused`, `expired`, …), or why it was
/// never asked.
fn said_on_bus(bus: &pai_bus::Bus, line: &str) -> Result<String, String> {
    use std::sync::atomic::{AtomicU64, Ordering};
    use std::time::{Duration, Instant};
    static NEXT: AtomicU64 = AtomicU64::new(0);
    // The result is subscribed here, before the goal, so it can't be missed.
    let mut client = pai_bus::action::Client::new_private(bus, SAY_ACTION, SAY_STEM, SAY_SOURCE)
        .map_err(|error| format!("no say action: {error}"))?;
    let body: serde_json::Value =
        serde_json::from_str(&ask_line(line)).map_err(|error| error.to_string())?;
    let call = format!(
        "body-{}-{}",
        std::process::id(),
        NEXT.fetch_add(1, Ordering::Relaxed)
    );
    let goal = match client.goal(&call, &body, SAY_CALL_WAIT) {
        Ok(Ok(goal)) => goal,
        Ok(Err(reason)) => return Ok(format!("refused ({reason})")),
        Err(error) => return Err(format!("the say action: {error}")),
    };
    let until = Instant::now() + Duration::from_millis(EXPIRES_MS) + Duration::from_secs(10);
    while Instant::now() < until {
        if let Ok(Some(result)) = client.result(Duration::from_millis(50))
            && result.goal_id == goal
        {
            return Ok(result
                .body
                .get("outcome")
                .and_then(serde_json::Value::as_str)
                .unwrap_or("ended")
                .to_owned());
        }
    }
    Ok("no outcome".to_owned())
}

#[cfg(test)]
mod tests {
    use super::*;

    /// #7281: the line is said once, as the lamp is seated, and not again
    /// while it stays seated; the next seat says it again, the line for that
    /// seat; quiet hours say nothing.
    #[test]
    fn the_say_ask_is_written_once_a_seat() {
        let mut say = SeatSay::default();
        let lines: Vec<_> = [
            (false, false),
            (true, true),
            (true, true),
            (true, true),
            (false, false),
        ]
        .into_iter()
        .filter_map(|(seated, rests)| say.step(seated, rests, || false))
        .collect();
        assert_eq!(lines, [RESTS]);
        assert_eq!(say.step(true, false, || false), Some(WAITS));
        assert_eq!(say.step(true, false, || false), None);
        say.step(false, false, || false);
        assert_eq!(say.step(true, true, || true), None);
        assert_eq!(say.step(true, true, || false), None);
    }

    #[test]
    fn the_ask_is_exact_words() {
        let value: serde_json::Value = serde_json::from_str(&ask_line(WAITS)).unwrap();
        assert_eq!(value["text"], WAITS);
        assert_eq!(value["exact"], true);
        assert_eq!(value["skill"], SKILL);
    }

    /// The ask reaches the socket as one line, and the body does not wait.
    #[cfg(unix)]
    #[test]
    fn the_ask_is_written_to_the_say_socket() {
        use std::io::{BufRead, BufReader, Write};
        let dir = std::env::temp_dir().join(format!("seat-say-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("say.sock");
        let _ = std::fs::remove_file(&path);
        let listener = std::os::unix::net::UnixListener::bind(&path).unwrap();
        ask(&path, RESTS);
        let (mut stream, _) = listener.accept().unwrap();
        let mut line = String::new();
        BufReader::new(stream.try_clone().unwrap())
            .read_line(&mut line)
            .unwrap();
        assert_eq!(line.trim_end(), ask_line(RESTS));
        stream.write_all(b"{\"outcome\":\"spoken\"}\n").unwrap();
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// The bus way: the goal is the socket's ask, word for word, and the
    /// line's outcome is the action's result; a refusal says why.
    #[test]
    fn the_ask_goes_to_the_say_action() {
        use pai_bus::action::{Outcome, Server};
        use pai_bus::service::{Caller, Writer};
        use std::time::Duration;
        let root = format!("/tmp/seatsay{}", std::process::id());
        std::fs::create_dir_all(&root).unwrap();
        let bus = pai_bus::Bus::new(&root).unwrap();
        let mut voice = Server::bind_private_for_test(
            &bus,
            SAY_ACTION,
            SAY_STEM,
            "voice",
            // The product's writer is `pai-body.service` as `pai`; `root`
            // is a user every test machine has.
            &[Writer::new("pai-body.service", "root")],
            Caller {
                pid: 1,
                uid: 0,
                unit: Some("pai-body.service".into()),
            },
        )
        .unwrap();
        let wait = Duration::from_secs(10);
        std::thread::scope(|scope| {
            let asked = scope.spawn(|| said_on_bus(&bus, RESTS));
            let goal = voice.recv_goal(wait).unwrap().expect("a goal");
            let line: serde_json::Value = serde_json::from_str(&ask_line(RESTS)).unwrap();
            assert_eq!(goal.body, line);
            let id = voice.accept(goal).unwrap();
            voice
                .finish(
                    &id,
                    Outcome::Succeeded,
                    &serde_json::json!({"outcome":"spoken"}),
                )
                .unwrap();
            assert_eq!(asked.join().unwrap(), Ok("spoken".to_owned()));
            let asked = scope.spawn(|| said_on_bus(&bus, WAITS));
            let goal = voice.recv_goal(wait).unwrap().expect("a goal");
            voice.refuse(goal, "privacy").unwrap();
            assert_eq!(asked.join().unwrap(), Ok("refused (privacy)".to_owned()));
        });
        let _ = std::fs::remove_dir_all(&root);
    }
}
