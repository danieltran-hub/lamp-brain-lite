"""Minimal asyncio client for the lampOS bus (see os/crates/bus, docs bus.md).

Layout under the root (default /run/pai-bus, or $PAI_BUS_ROOT):
    <topic>/subs/<name>.<pid>.<n>.sock    one SOCK_DGRAM per subscriber
    <topic>/pubs/<name>.<pid>.<boot>      publisher lease, touched every second
    <topic>/latest                        newest value of a `latest` topic
A message is one datagram: a JSON header line, "\n", then the payload.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import socket
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator

ROOT = os.environ.get("PAI_BUS_ROOT") or os.environ.get("LAMP_BUS_ROOT") or "/run/pai-bus"
MAX = 60_000
TOPIC_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}(/[a-z][a-z0-9_]{0,31})*$")
TYPE_PREFIX = os.environ.get("BUS_TYPE_PREFIX", "pai_msgs")


@dataclass
class Msg:
    topic: str
    header: dict
    data: Any  # parsed JSON, raw bytes for pcm, or None

    @property
    def source(self) -> str:
        return self.header.get("source", "")


def _parse(dgram: bytes) -> tuple[dict, Any]:
    head, _, payload = dgram.partition(b"\n")
    header = json.loads(head)
    enc = header.get("enc")
    if enc == "json":
        data = json.loads(payload) if payload else None
    elif enc == "json+pcm":
        meta, _, pcm = payload.partition(b"\n")
        data = {"audio": json.loads(meta), "pcm": pcm}
    else:
        data = None
    return header, data


class Subscription:
    def __init__(self, bus: "Bus", topic: str, name: str, queue_max: int = 256):
        self.topic = topic
        self.queue: asyncio.Queue[Msg] = asyncio.Queue(queue_max)
        self.dropped = 0
        d = os.path.join(bus.root, topic, "subs")
        os.makedirs(d, mode=0o770, exist_ok=True)
        for n in range(8):
            base = os.path.join(d, f"{name}.{os.getpid()}.{bus._count()}")
            if not os.path.exists(base + ".sock"):
                break
        self.path = base + ".sock"
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 20)
        self.sock.bind(base + ".new")
        os.chmod(base + ".new", 0o660)
        os.rename(base + ".new", self.path)
        self.sock.setblocking(False)
        asyncio.get_running_loop().add_reader(self.sock.fileno(), self._on_readable)

    def _on_readable(self) -> None:
        while True:
            try:
                dgram = self.sock.recv(MAX + 1)
            except (BlockingIOError, InterruptedError):
                return
            try:
                header, data = _parse(dgram)
            except Exception:
                continue
            if self.queue.full():  # keep the newest: drop the oldest
                self.queue.get_nowait()
                self.dropped += 1
            self.queue.put_nowait(Msg(self.topic, header, data))

    def __aiter__(self) -> AsyncIterator[Msg]:
        return self._iter()

    async def _iter(self):
        while True:
            yield await self.queue.get()

    async def recv(self, timeout: float | None = None) -> Msg:
        return await asyncio.wait_for(self.queue.get(), timeout)

    def close(self) -> None:
        try:
            asyncio.get_running_loop().remove_reader(self.sock.fileno())
        except Exception:
            pass
        self.sock.close()
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass


class Publisher:
    def __init__(self, bus: "Bus", topic: str, kind: str, type_name: str | None):
        self.bus, self.topic, self.kind, self.type_name = bus, topic, kind, type_name
        self.dir = os.path.join(bus.root, topic)
        os.makedirs(os.path.join(self.dir, "subs"), mode=0o770, exist_ok=True)
        os.makedirs(os.path.join(self.dir, "pubs"), mode=0o770, exist_ok=True)
        self.lease = os.path.join(self.dir, "pubs", f"{bus.name}.{os.getpid()}.{bus.boot}")
        self.seq = 0
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 18)  # macOS: also the largest datagram
        self.sock.setblocking(False)
        self._subs: list[str] = []
        self._subs_at = 0.0
        self._lease_at = 0.0

    def _targets(self) -> list[str]:
        now = time.monotonic()
        if now - self._subs_at > 0.2:
            d = os.path.join(self.dir, "subs")
            try:
                self._subs = [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".sock")]
            except FileNotFoundError:
                self._subs = []
            self._subs_at = now
        return self._subs

    def _touch(self) -> None:
        now = time.monotonic()
        if now - self._lease_at >= 1.0:
            with open(self.lease, "a"):
                os.utime(self.lease)
            self._lease_at = now

    def publish(self, data: Any, expires_ms: int | None = None, raw: bytes | None = None,
                enc: str = "json") -> int:
        self.seq += 1
        header = {"topic": self.topic, "kind": self.kind, "enc": enc}
        if self.type_name:
            header["type"] = self.type_name
        header |= {"source": self.bus.name, "boot": self.bus.boot, "seq": self.seq,
                   "at_us": time.monotonic_ns() // 1000, "at_unix_ms": int(time.time() * 1000)}
        if expires_ms is not None:
            header["expires_ms"] = expires_ms
        payload = raw if raw is not None else (b"" if enc == "none" else json.dumps(data, separators=(",", ":")).encode())
        dgram = json.dumps(header, separators=(",", ":")).encode() + b"\n" + payload
        if len(dgram) > MAX:
            raise ValueError(f"{self.topic}: message of {len(dgram)} bytes is over {MAX}")
        self._touch()
        sent = 0
        for path in self._targets():
            try:
                self.sock.sendto(dgram, path)
                sent += 1
            except (BlockingIOError, ConnectionRefusedError, FileNotFoundError, PermissionError):
                pass
        if self.kind == "latest":
            tmp = os.path.join(self.dir, f".latest.{self.bus.boot}.new")
            with open(tmp, "wb") as f:
                f.write(dgram)
            os.chmod(tmp, 0o660)
            os.replace(tmp, os.path.join(self.dir, "latest"))
        return sent

    def close(self) -> None:
        try:
            os.unlink(self.lease)
        except FileNotFoundError:
            pass


class Bus:
    def __init__(self, name: str = "brain", root: str = ROOT):
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", name):
            raise ValueError(f"bad bus name {name!r}")
        self.name, self.root = name, root
        self.boot = secrets.token_hex(8)
        self._n = 0
        self._pubs: dict[str, Publisher] = {}
        self._subs: list[Subscription] = []

    def _count(self) -> int:
        self._n += 1
        return self._n - 1

    def topics(self) -> list[str]:
        out = []
        for dirpath, dirs, files in os.walk(self.root):
            if "declaration" in files or "latest" in files:
                out.append(os.path.relpath(dirpath, self.root))
            dirs[:] = [d for d in dirs if d not in ("subs", "pubs")]
        return sorted(out)

    def has_listener(self, topic: str) -> bool:
        try:
            return any(os.scandir(os.path.join(self.root, topic, "subs")))
        except OSError:
            return False

    def declaration(self, topic: str) -> dict | None:
        try:
            with open(os.path.join(self.root, topic, "declaration")) as f:
                return json.load(f)
        except (FileNotFoundError, ValueError):
            return None

    def subscribe(self, topic: str, queue_max: int = 256) -> Subscription:
        if not TOPIC_RE.match(topic):
            raise ValueError(f"bad topic {topic!r}")
        sub = Subscription(self, topic, self.name, queue_max)
        self._subs.append(sub)
        return sub

    def latest(self, topic: str, max_age_ms: int | None = None) -> Msg | None:
        try:
            with open(os.path.join(self.root, topic, "latest"), "rb") as f:
                header, data = _parse(f.read())
        except (FileNotFoundError, ValueError):
            return None
        if max_age_ms is not None and time.time() * 1000 - header.get("at_unix_ms", 0) > max_age_ms:
            return None
        return Msg(topic, header, data)

    def publish(self, topic: str, data: Any, kind: str | None = None, type_name: str | None = None,
                expires_ms: int | None = None, raw: bytes | None = None, enc: str = "json") -> int:
        if not TOPIC_RE.match(topic):
            raise ValueError(f"bad topic {topic!r}")
        pub = self._pubs.get(topic)
        if pub is None:
            decl = self.declaration(topic) or {}
            pub = Publisher(self, topic, kind or decl.get("kind", "event"), type_name or decl.get("type"))
            self._pubs[topic] = pub
        return pub.publish(data, expires_ms=expires_ms, raw=raw, enc=enc)

    def alive(self) -> None:
        """Renew every publisher's lease (call about once a second when quiet)."""
        for p in self._pubs.values():
            p._touch()

    def close(self) -> None:
        for s in self._subs:
            s.close()
        for p in self._pubs.values():
            p.close()


async def call_unix_line(path: str, request: dict, timeout: float = 5.0) -> AsyncIterator[dict]:
    """A JSON-lines call over a SOCK_STREAM unix socket (say.sock and friends)."""
    reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(path), timeout)
    try:
        writer.write(json.dumps(request).encode() + b"\n")
        await writer.drain()
        while line := await reader.readline():
            yield json.loads(line)
    finally:
        writer.close()


def send_unix_dgram(path: str, request: dict) -> None:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 18)  # a Mac takes 2 kB otherwise, less than a long move
        s.sendto(json.dumps(request).encode(), path)
    finally:
        s.close()
