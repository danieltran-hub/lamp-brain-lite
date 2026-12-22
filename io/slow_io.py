"""slow-io: the slow brain on the bus. Long work goes to a Hermes agent (DeepSeek) that lives on
the lamp between jobs; the fast brain only publishes and listens.

  slow/ask    {id, task, then?}     a job; `then` is the asker's note to itself, sent back with the result
  slow/steer  {id?, text}           new guidance for a job while it runs (or before it starts)
  slow/stop   {id?}
  slow/ack    {id}                  the result arrived
      ->
  slow/accepted {id, ahead}         at once
  slow/update   {id, task, text, minutes}                  now and then while it works (low priority)
  slow/result   {id, task, then, status, text, minutes}    done | failed (high priority), said again
                                                           until acknowledged, across restarts of either side
  slow/state    {jobs: [...]}       what is waiting and running

One job at a time, in one lasting session, so the agent remembers earlier work.

It also forwards the agent's model calls to the relay on 127.0.0.1, adding the device credential here:
the agent runs shell commands and reads the web, so it is never given the key.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import ssl
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).parent.parent / "brain"))
from bus import Bus  # noqa: E402
from llm import LLM  # noqa: E402  (its HTTP body reader)

HERMES = ("127.0.0.1", int(os.environ.get("SLOW_HERMES_PORT", "8643")))
FORWARD_PORT = int(os.environ.get("SLOW_FORWARD_PORT", "7743"))
MODEL_BASE = os.environ.get("SLOW_MODEL_BASE", "https://campaign-api.autonomous.ai/api/v1/ai/v1/deepseek")
CREDENTIAL = os.environ.get("VOICE_CREDENTIAL", "/etc/pai/voice/credential")
STATE = Path(os.environ.get("SLOW_STATE", "/var/lib/lite-slow-io"))
UPDATE_EVERY_S = float(os.environ.get("SLOW_UPDATE_EVERY_S", "10"))
RESEND_S = float(os.environ.get("SLOW_RESEND_S", "15"))
MOST_MINUTES = float(os.environ.get("SLOW_MOST_MINUTES", "60"))
RESULT_CHARS = 3000

INSTRUCTIONS = """You are the slow, careful mind of a small robot desk lamp. Its fast mind talks with people and hands you
the work that takes time: research, code, plans, comparisons, long writing. You have a shell, files and the
web; you cannot move the lamp, see or speak. Work on your own to the end: nobody can answer a question while
you work, so take the sensible reading and say which one you took. Messages that arrive while you work are
new guidance from the person: follow them.
Keep files in your working folder, one folder a job. Before each longer stage, say in one short plain
sentence what you are doing.
Your final answer is read by the fast mind and mostly SPOKEN: start with the result itself in one to three
plain sentences, no markdown, no lists, no links. Then, if needed, a blank line and the details, under 300 words,
with file paths and sources. Say plainly what you could not do or check."""


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


class HermesError(RuntimeError):
    def __init__(self, status: int, body: str):
        super().__init__(f"Hermes answered {status}: {body[:200]}")
        self.status = status


class Hermes:
    """The few calls needed of Hermes's own API server."""

    def __init__(self, key: str, address=HERMES):
        self.key, self.address = key, address

    async def _open(self, method: str, path: str, body: dict | None):
        reader, writer = await asyncio.wait_for(asyncio.open_connection(*self.address, limit=1 << 22), 5)
        data = json.dumps(body).encode() if body is not None else b""
        writer.write((f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nauthorization: Bearer {self.key}\r\n"
                      f"content-type: application/json\r\ncontent-length: {len(data)}\r\nconnection: close\r\n\r\n").encode()
                     + data)
        await writer.drain()
        status = int((await asyncio.wait_for(reader.readline(), 30)).split()[1])
        headers = {}
        while (line := await reader.readline()) not in (b"\r\n", b""):
            k, _, v = line.decode().partition(":")
            headers[k.strip().lower()] = v.strip()
        chunks = LLM._body_chunks(reader, headers, headers.get("transfer-encoding", "").lower() == "chunked")
        return status, chunks, writer

    async def call(self, method: str, path: str, body: dict | None = None) -> dict:
        status, chunks, writer = await self._open(method, path, body)
        try:
            raw = b"".join([c async for c in chunks])
        finally:
            writer.close()
        if status >= 300:
            raise HermesError(status, raw.decode(errors="replace"))
        return json.loads(raw or b"{}")

    async def events(self, run: str):
        status, chunks, writer = await self._open("GET", f"/v1/runs/{run}/events", None)
        try:
            if status != 200:
                raise HermesError(status, "no events")
            buf = b""
            while True:
                piece = await asyncio.wait_for(anext(chunks, None), 60)  # it says it is alive every 10 s
                if piece is None:
                    return
                buf += piece
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if line.startswith(b"data:"):
                        try:
                            yield json.loads(line[5:])
                        except ValueError:
                            pass
        finally:
            writer.close()


def short(text: str, n: int) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= n else text[:n - 1] + "…"


class Slow:
    def __init__(self, bus: Bus, hermes: Hermes, state: Path = STATE):
        self.bus, self.hermes = bus, hermes
        self.file = state / "jobs.json"
        state.mkdir(parents=True, exist_ok=True)
        kept = json.loads(self.file.read_text()) if self.file.exists() else {}
        self.session = kept.get("session") or f"lamp-slow-{int(time.time())}"
        self.jobs: list[dict] = kept.get("jobs", [])
        self.new = asyncio.Event()
        self.new.set()

    def save(self) -> None:
        done = [j for j in self.jobs if j["status"] in ("done", "failed", "stopped") and j.get("acked")]
        self.jobs = [j for j in self.jobs if j not in done[:-20]]
        tmp = self.file.with_suffix(".new")
        tmp.write_text(json.dumps({"session": self.session, "jobs": self.jobs}, indent=1, ensure_ascii=False))
        tmp.replace(self.file)
        self.tell_state()

    def tell_state(self) -> None:
        live = [{"id": j["id"], "task": short(j["task"], 120), "status": j["status"], "minutes": self.minutes(j),
                 "lately": j.get("lately", "")} for j in self.jobs if j["status"] in ("waiting", "running")]
        self.bus.publish("slow/state", {"jobs": live}, kind="latest")

    @staticmethod
    def minutes(j: dict) -> float:
        return round((time.time() - j.get("started", time.time())) / 60, 1)

    def find(self, jid: str | None) -> dict | None:
        live = [j for j in self.jobs if j["status"] in ("running", "waiting")]
        if jid:
            return next((j for j in live if j["id"] == jid), None)
        return live[0] if live else None  # the running one is always first

    # ---- from the bus ------------------------------------------------------------------
    def ask(self, d: dict) -> None:
        task = str(d.get("task") or "").strip()
        if not task:
            return
        jid = str(d.get("id") or secrets.token_hex(2))
        if not any(j["id"] == jid for j in self.jobs):
            log("job", jid, short(task, 160))
            self.jobs.append({"id": jid, "task": task, "then": str(d.get("then") or ""), "status": "waiting",
                              "asked": time.time()})
            self.save()
            self.new.set()
        ahead = sum(j["status"] in ("waiting", "running") and j["id"] != jid for j in self.jobs)
        self.bus.publish("slow/accepted", {"id": jid, "ahead": ahead}, kind="event")

    async def steer(self, d: dict) -> None:
        text, j = str(d.get("text") or "").strip(), self.find(d.get("id"))
        if not text:
            return
        if j is None:
            return self.update({"id": d.get("id"), "task": ""}, "not steered: that job is not running any more")
        if j["status"] == "waiting" or not j.get("run"):
            j["task"] += f"\n\nAdded since: {text}"
            self.save()
            return self.update(j, f"noted before it started: {short(text, 80)}")
        try:
            await self.hermes.call("POST", f"/v1/runs/{j['run']}/steer", {"text": text})
            log("steered", j["id"], short(text, 100))
            self.update(j, f"took in the new guidance: {short(text, 80)}")
        except (HermesError, OSError, asyncio.TimeoutError) as e:
            log("steer kept for a further turn:", e)
            j["more"] = (j.get("more", "") + "\n" + text).strip()  # it was just finishing: go on after

    async def stop(self, d: dict) -> None:
        j = self.find(d.get("id"))
        if not j:
            return
        running, j["status"] = j["status"] == "running", "stopped"
        j["acked"] = True  # the asker knows
        self.save()
        self.update(j, "stopped")
        if running and j.get("run"):
            try:
                await self.hermes.call("POST", f"/v1/runs/{j['run']}/stop", {})
            except (HermesError, OSError, asyncio.TimeoutError) as e:
                log("stop:", e)

    def ack(self, d: dict) -> None:
        for j in self.jobs:
            if j["id"] == d.get("id") and j["status"] in ("done", "failed") and not j.get("acked"):
                j["acked"] = True
                self.save()

    # ---- to the bus --------------------------------------------------------------------
    def update(self, j: dict, text: str) -> None:
        self.bus.publish("slow/update", {"id": j["id"], "task": short(j["task"], 60), "text": short(text, 220),
                                         "minutes": self.minutes(j)}, kind="event")

    def result(self, j: dict) -> None:
        j["sent"] = time.time()
        self.bus.publish("slow/result", {k: j.get(k) for k in ("id", "then", "status", "text")}
                         | {"task": short(j["task"], 300), "minutes": j.get("took", 0)}, kind="event")

    # ---- working -----------------------------------------------------------------------
    async def follow(self, j: dict, run: str) -> tuple[str, str, str]:
        """One run to its end: status, its answer, guidance that came too late for it."""
        told, news = time.time(), ""
        end: dict = {}
        async for e in self.hermes.events(run):
            kind = e.get("event") or e.get("type") or ""
            if kind == "message.interim" and e.get("text"):
                news = short(e["text"], 220)
            elif kind == "tool.started":
                news = news or short(f"using {e.get('tool')}: {e.get('preview') or ''}", 160)
            elif kind == "approval.request":  # nobody is there to judge a command: no
                log("refused:", short(e.get("command") or e.get("description") or "", 200))
                await self.hermes.call("POST", f"/v1/runs/{run}/approval",
                                       {"choice": "deny"} | ({"request_id": e["request_id"]} if e.get("request_id") else {}))
                news = "a risky command was refused; it is finding another way"
            elif kind in ("run.completed", "run.failed", "run.cancelled", "run.interrupted"):
                end = e
                break
            if news and time.time() - told > UPDATE_EVERY_S:
                j["lately"] = news
                self.update(j, news)
                self.tell_state()
                told, news = time.time(), ""
            if time.time() - j["started"] > MOST_MINUTES * 60:
                await self.hermes.call("POST", f"/v1/runs/{run}/stop", {})
                return "failed", f"It took over {MOST_MINUTES:.0f} minutes and was stopped.", ""
        if not end:  # the stream ended early: ask how it stands
            end = await self.hermes.call("GET", f"/v1/runs/{run}")
            if end.get("status") in ("running", "queued"):
                raise ConnectionError("the event stream broke")
        good = (end.get("event") or "") == "run.completed" or end.get("status") == "completed"
        text = end.get("output") or end.get("error") or ("" if good else "It stopped without an answer.")
        if not isinstance(text, str):
            text = json.dumps(text, ensure_ascii=False)
        return ("done" if good else "failed"), text.strip(), str(end.get("pending_steer") or "")

    async def work(self, j: dict) -> None:
        j.setdefault("started", time.time())
        j["status"] = "running"
        self.save()
        text, status, words = "", "failed", j["task"]
        while True:
            for attempt in range(40):
                try:
                    if not j.get("run"):
                        r = await self.hermes.call("POST", "/v1/runs", {"input": words, "session_id": self.session,
                                                                         "instructions": INSTRUCTIONS})
                        j["run"] = r["run_id"]
                        self.save()
                    status, text, late = await self.follow(j, j["run"])
                    break
                except HermesError as e:
                    if e.status == 404 and j.get("run"):  # it restarted: doing half a job twice could do harm
                        status, text, late = "failed", "The slow brain restarted in the middle of it. Ask again if it still matters.", ""
                        break
                    log("hermes:", e)
                    if e.status not in (409, 429, 500, 502, 503):
                        status, text, late = "failed", str(e), ""
                        break
                except (OSError, asyncio.TimeoutError, ConnectionError) as e:
                    log("hermes not reachable yet:", type(e).__name__, e)
                await asyncio.sleep(3)
            else:
                status, text, late = "failed", "The slow brain could not be reached.", ""
            words = "\n".join(x for x in (late, j.pop("more", "")) if x)
            if j["status"] == "stopped" or status == "failed" or not words:
                break
            j.pop("run", None)  # guidance came as it finished: a further turn with it
        if j["status"] != "stopped":
            j.update(status=status, text=text if len(text) <= RESULT_CHARS else text[:RESULT_CHARS] + " […cut]",
                     took=self.minutes(j))
            log(status, j["id"], f"{j['took']} min", short(text, 200))
            self.save()
            self.result(j)

    async def worker(self) -> None:
        while True:
            j = next((j for j in self.jobs if j["status"] == "running"), None) \
                or next((j for j in self.jobs if j["status"] == "waiting"), None)
            if j is None:
                self.new.clear()
                await self.new.wait()
                continue
            try:
                await self.work(j)
            except Exception as e:  # noqa: BLE001
                log("job broke:", type(e).__name__, e)
                j.update(status="failed", text=f"Something broke: {e}", took=self.minutes(j))
                self.save()
                self.result(j)

    async def follow_topic(self, topic: str, fn) -> None:
        async for m in self.bus.subscribe(topic):
            try:
                r = fn(m.data or {})
                if asyncio.iscoroutine(r):
                    asyncio.ensure_future(r)
            except Exception as e:  # noqa: BLE001
                log(topic, "failed:", e)

    async def resend(self) -> None:
        while True:
            self.tell_state()
            for j in self.jobs:
                if j["status"] in ("done", "failed") and not j.get("acked") and time.time() - j.get("sent", 0) > RESEND_S:
                    self.result(j)
            self.bus.alive()
            await asyncio.sleep(1)

    async def run(self) -> None:
        await asyncio.gather(self.follow_topic("slow/ask", self.ask), self.follow_topic("slow/steer", self.steer),
                             self.follow_topic("slow/stop", self.stop), self.follow_topic("slow/ack", self.ack),
                             self.worker(), self.resend())


class Forwarder:
    """POST /v1/chat/completions and GET /v1/models from the agent, on to the relay with the key."""

    def __init__(self, token: str, key: str, base: str = MODEL_BASE):
        self.token, self.key, self.base = token, key, urlsplit(base)

    async def serve(self) -> None:
        server = await asyncio.start_server(self.handle, "127.0.0.1", FORWARD_PORT, limit=1 << 20)
        async with server:
            await server.serve_forever()

    async def handle(self, reader, writer) -> None:
        up = None
        try:
            method, path, _ = (await reader.readline()).decode().split()
            headers = {}
            while (line := await reader.readline()) not in (b"\r\n", b""):
                k, _, v = line.decode().partition(":")
                headers[k.strip().lower()] = v.strip()
            chunked = headers.get("transfer-encoding", "").lower() == "chunked"
            body = await LLM._read_body(reader, headers, chunked) if chunked or "content-length" in headers else b""
            route = path.split("?")[0].removeprefix("/v1")
            allowed = (method, route) in (("POST", "/chat/completions"), ("GET", "/models"))
            if not secrets.compare_digest(headers.get("authorization", ""), f"Bearer {self.token}") or not allowed:
                writer.write(b"HTTP/1.1 403 Forbidden\r\ncontent-length: 0\r\nconnection: close\r\n\r\n")
                return
            host = self.base.hostname
            up_reader, up = await asyncio.wait_for(asyncio.open_connection(
                host, 443, ssl=ssl.create_default_context(), server_hostname=host), 15)
            up.write((f"{method} {self.base.path}{route} HTTP/1.1\r\nHost: {host}\r\nauthorization: Bearer {self.key}\r\n"
                      f"content-type: application/json\r\naccept: {headers.get('accept', '*/*')}\r\n"
                      f"user-agent: lamp-brain/0.1\r\ncontent-length: {len(body)}\r\nconnection: close\r\n\r\n").encode() + body)
            await up.drain()
            while piece := await up_reader.read(65536):
                writer.write(piece)
                await writer.drain()
        except (OSError, ValueError, asyncio.TimeoutError, asyncio.IncompleteReadError) as e:
            log("forwarding failed:", type(e).__name__, e)
        finally:
            if up:
                up.close()
            writer.close()


async def main() -> None:
    slow = Slow(Bus("slow"), Hermes(os.environ["API_SERVER_KEY"]))
    log("slow-io ready:", sum(j["status"] in ("waiting", "running") for j in slow.jobs), "jobs open")
    await asyncio.gather(slow.run(), Forwarder(os.environ["SLOW_LLM_KEY"], Path(CREDENTIAL).read_text().strip()).serve())


if __name__ == "__main__":
    asyncio.run(main())
