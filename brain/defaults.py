"""Monitors the brain starts with on its first boot. After that, its own saved set
(state/monitors.json) is loaded instead, so it can change or stop these."""

DEFAULT_MONITORS = {
    "heard": '''@on("voice/heard")
async def heard(m):
    d = m.data or {}
    text = (d.get("text") or "").strip()
    if d.get("finished") and text:
        sure = " (to you)" if d.get("called") else ""
        wake(f'"{text}"{sure}', interrupt=True)''',

    "touched": '''@on("controls/touch", "controls/pet")
async def touched(m, _s={"last": 0.0}):  # a default dict keeps state across calls
    import time
    now = time.monotonic()
    if now - _s["last"] > 3:  # one wake per touch, not one per sample
        _s["last"] = now
        kind = (m.data or {}).get("gesture") or (m.data or {}).get("kind") or m.topic.split("/")[1]
        wake(f"head touched ({kind})")''',

    "presence": '''@on("room/presence")
async def presence(m, _s={"someone": None}):
    someone = bool((m.data or {}).get("someone"))
    if someone != _s["someone"]:
        if _s["someone"] is not None:
            note("someone is here now" if someone else "nobody is around any more")
        _s["someone"] = someone''',

    "sudden": '''@on("ears/sudden")
async def sudden(m):
    note(f"a sudden loud sound ({(m.data or {}).get('db', '?')} dB)")''',

    "moment": '''@on("life/moment")
async def moment(m):  # stop this to stop acting on your own
    d = m.data or {}
    who = "Someone is here" if d.get("someone") else "Nobody is here"
    wake(f"a free moment: {d.get('reason')}. You feel {d.get('mood')}: {robot.shows(d.get('mood'))}. {who}")''',

    "slow_update": '''@on("slow/update")
async def slow_update(m):
    d = m.data or {}
    note(f"slow brain, job {d.get('id')} ({d.get('task')}), {d.get('minutes')} min in: {d.get('text')}")''',

    "slow_result": '''@on("slow/result")
async def slow_result(m, _s={"seen": []}):
    d = m.data or {}
    robot.publish("slow/ack", {"id": d.get("id")}, kind="event")  # it is sent again until then
    if d.get("id") in _s["seen"]:
        return
    _s["seen"] = (_s["seen"] + [d.get("id")])[-50:]
    here = robot.someone_here()
    wake(f"the slow brain {'finished' if d.get('status') == 'done' else 'FAILED'} job {d.get('id')} "
         f"after {d.get('minutes')} min. Asked: {d.get('task')}\\nYour note for now: {d.get('then') or '(none)'}\\n"
         f"Result: {d.get('text')}\\n"
         + ("Someone is here: tell them now, in parts of one or two sentences, a movement with each." if here else
            "NOBODY is here, say() would be missed: call tell_when_back('...the answer in one or two sentences...') now, or it is lost.")
         + " Only if your note asks for silence: pass.")''',

    "reminders": '''@on("schedule/due")
async def reminders(m):
    if m.data:
        wake(f"reminder due: {m.data}")''',
}

# What a default was before. A saved one that is still word for word this gets today's; one the brain changed stays.
FORMER = {
    "moment": ['''@on("life/moment")
async def moment(m):  # stop this to stop acting on your own
    d = m.data or {}
    who = "someone is here" if d.get("someone") else "nobody is here"
    wake(f"a free moment: {d.get('reason')}. You feel {d.get('mood')}; {who}")'''],
}
