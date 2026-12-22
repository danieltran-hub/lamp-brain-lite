"""DeepSeek flash with the same stream() as llm.LLM, over the relay."""
import asyncio, http.client, json, os, threading, time
from pathlib import Path
from urllib.parse import urlsplit
U = urlsplit("https://campaign-api.autonomous.ai/api/v1/ai/v1/deepseek")
KEY = (Path(__file__).resolve().parents[2] / ".relay-key").read_text().strip()


def flat(c):
    return c if isinstance(c, str) else "\n\n".join(b.get("text", "") for b in c)


class DS:
    model = "deepseek-flash"

    def __init__(self):
        self.last_ttft_ms, self.conn, self.used = None, None, []

    async def stream(self, system, messages, max_tokens=600, stop=None, temperature=None):
        body = {"model": self.model, "stream": True, "stream_options": {"include_usage": True}, "max_tokens": max_tokens,
                "thinking": {"type": "disabled"},
                "messages": [{"role": "system", "content": flat(system)}, *({"role": m["role"], "content": flat(m["content"])} for m in messages)]}
        if stop: body["stop"] = stop
        if temperature is not None: body["temperature"] = temperature
        q, loop, gone = asyncio.Queue(), asyncio.get_running_loop(), threading.Event()
        put = lambda x: loop.call_soon_threadsafe(q.put_nowait, x)

        def work():
            conn, self.conn = self.conn, None
            try:
                for again in (True, False):
                    try:
                        conn = conn or http.client.HTTPSConnection(U.netloc, timeout=25)
                        conn.request("POST", U.path + "/chat/completions", json.dumps(body),
                                     {"authorization": "Bearer " + KEY, "content-type": "application/json", "user-agent": "lamp-brain/0.1"})
                        r = conn.getresponse(); break
                    except (OSError, http.client.HTTPException):
                        conn = None
                        if not again: raise
                if r.status != 200:
                    raise RuntimeError(f"relay HTTP {r.status}: {r.read(200)!r}")
                for line in r:
                    if gone.is_set(): return
                    line = line.strip()
                    if not line.startswith(b"data:") or line.endswith(b"[DONE]"): continue
                    d = json.loads(line[5:])
                    if d.get("usage"): self.used.append(d["usage"])
                    if x := ((d.get("choices") or [{}])[0].get("delta") or {}).get("content"): put(x)
                self.conn = conn
                put(None)
            except Exception as e:  # noqa: BLE001
                put(e)
        t0, self.last_ttft_ms = time.monotonic(), None
        threading.Thread(target=work, daemon=True).start()
        try:
            while (x := await q.get()) is not None:
                if isinstance(x, Exception): raise x
                if self.last_ttft_ms is None: self.last_ttft_ms = (time.monotonic() - t0) * 1000
                yield x
        finally:
            gone.set()

    async def complete(self, system, messages, max_tokens=1500):
        return "".join([t async for t in self.stream(system, messages, max_tokens)])

    async def warm(self, system, messages):
        async for _ in self.stream(system, messages + [{"role": "user", "content": "."}], max_tokens=1): pass
