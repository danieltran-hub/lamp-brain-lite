"""Streaming Anthropic-Messages client with a kept-alive connection (no dependencies).

Why not an SDK: the lamp has a bare Python 3.11, and the two things that matter for
latency are under our control here:
  * one TLS connection kept open and re-used (no handshake per turn),
  * text streamed token by token (the gateway sends tool-call JSON in one piece,
    so the brain writes plain code as text instead of using tool_use).
"""

from __future__ import annotations

import asyncio
import json
import os
import ssl
import time
from typing import AsyncIterator
from urllib.parse import urlsplit


def load_env(path: str) -> dict:
    env = {}
    if os.path.exists(path):
        for line in open(path):
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k] = v
    return env


class LLM:
    def __init__(self, base_url: str, api_key: str, model: str):
        u = urlsplit(base_url.rstrip("/"))
        self.host, self.port = u.hostname, u.port or (443 if u.scheme == "https" else 80)
        self.tls = u.scheme == "https"
        self.path = (u.path or "") + "/v1/messages"
        self.api_key, self.model = api_key, model
        self._conn: tuple[asyncio.StreamReader, asyncio.StreamWriter] | None = None
        self._spare: asyncio.Future | None = None
        self._lock = asyncio.Lock()
        self.last_ttft_ms: float | None = None

    @classmethod
    def from_env(cls, env: dict) -> "LLM":
        return cls(env["ANTHROPIC_BASE_URL"], env["ANTHROPIC_API_KEY"], env["ANTHROPIC_BASE_MODEL"])

    async def _connect(self):
        spare, self._spare = self._spare, None
        try:
            self._conn = await spare if spare else await self._open()
        except OSError:
            self._conn = await self._open()
        return self._conn

    async def _request(self, body: dict):
        data = json.dumps(body).encode()
        head = (f"POST {self.path} HTTP/1.1\r\nHost: {self.host}\r\n"
                "content-type: application/json\r\nanthropic-version: 2023-06-01\r\n"
                f"x-api-key: {self.api_key}\r\nuser-agent: lamp-brain/0.1\r\n"
                "accept: text/event-stream\r\nconnection: keep-alive\r\n"
                f"content-length: {len(data)}\r\n\r\n").encode()
        for attempt in (0, 1):  # a kept connection may have been closed by the server
            reader, writer = self._conn or await self._connect()
            try:
                writer.write(head + data)
                await writer.drain()
                status = await reader.readline()
                if not status:
                    raise ConnectionError("closed")
                return reader, writer, status
            except (ConnectionError, OSError):
                self._drop()
                if attempt:
                    raise

    def _drop(self):
        """Close the connection and open a spare at once, so the next turn does not
        pay for a TLS handshake (about 1 s from the lamp)."""
        if self._conn:
            self._conn[1].close()
        self._conn = None
        self._spare = asyncio.ensure_future(self._open())

    async def _open(self):
        ctx = ssl.create_default_context() if self.tls else None
        return await asyncio.open_connection(self.host, self.port, ssl=ctx,
                                             server_hostname=self.host if self.tls else None)

    async def stream(self, system, messages, max_tokens: int = 600, stop=None,
                     temperature: float | None = None) -> AsyncIterator[str]:
        """Yield text deltas. Cancelling the consumer drops the connection."""
        body = {"model": self.model, "max_tokens": max_tokens, "stream": True,
                "thinking": {"type": "disabled"}, "system": system, "messages": messages}
        if stop:
            body["stop_sequences"] = stop
        if temperature is not None:
            body["temperature"] = temperature
        async with self._lock:
            t0 = time.monotonic()
            self.last_ttft_ms = None
            reader, writer, status = await self._request(body)
            headers = {}
            while (line := await reader.readline()) not in (b"\r\n", b""):
                k, _, v = line.decode().partition(":")
                headers[k.strip().lower()] = v.strip()
            code = int(status.split()[1])
            chunked = headers.get("transfer-encoding", "").lower() == "chunked"
            done = False
            try:
                if code != 200:
                    raw = await self._read_body(reader, headers, chunked)
                    raise RuntimeError(f"LLM HTTP {code}: {raw[:300]!r}")
                buf = b""
                async for piece in self._body_chunks(reader, headers, chunked):
                    buf += piece
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        line = line.strip()
                        if not line.startswith(b"data:"):
                            continue
                        ev = json.loads(line[5:])
                        t = ev.get("type")
                        if t == "content_block_delta" and ev["delta"].get("type") == "text_delta":
                            if self.last_ttft_ms is None:
                                self.last_ttft_ms = (time.monotonic() - t0) * 1000
                            yield ev["delta"]["text"]
                        elif t == "error":
                            raise RuntimeError(f"LLM error: {ev}")
                done = True
            finally:
                if not done or headers.get("connection", "").lower() == "close":
                    self._drop()  # mid-stream cancel: the connection is not reusable

    async def complete(self, system, messages, max_tokens: int = 1500) -> str:
        return "".join([t async for t in self.stream(system, messages, max_tokens)])

    async def warm(self, system, messages) -> None:
        """One-token request so the gateway caches this prefix before it is needed."""
        async for _ in self.stream(system, messages + [{"role": "user", "content": "."}], max_tokens=1):
            pass

    @staticmethod
    async def _read_body(reader, headers, chunked) -> bytes:
        out = b""
        async for p in LLM._body_chunks(reader, headers, chunked):
            out += p
        return out

    @staticmethod
    async def _body_chunks(reader, headers, chunked):
        if chunked:
            while True:
                size = int((await reader.readline()).split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    await reader.readline()
                    return
                yield await reader.readexactly(size)
                await reader.readline()
        elif "content-length" in headers:
            yield await reader.readexactly(int(headers["content-length"]))
        else:
            while piece := await reader.read(65536):
                yield piece
