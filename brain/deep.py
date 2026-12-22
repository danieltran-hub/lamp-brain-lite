"""DeepSeek through the production relay, for thinking nobody waits for: what to remember.
Same `complete()` as llm.LLM, on its own connection, so a person speaking meanwhile is not held up."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

from web import CREDENTIAL, RELAY, Https


class Deep:
    def __init__(self, model: str | None = None, thinking: bool | None = None):
        self.model = model or os.environ.get("MEMORY_MODEL", "deepseek-flash")
        self.thinking = os.environ.get("MEMORY_THINKING", "1") == "1" if thinking is None else thinking
        self.https = Https()
        self.last: dict = {}

    async def complete(self, system: str, messages: list[dict], max_tokens: int = 8000) -> str:
        body = {"model": self.model, "max_tokens": max_tokens, "response_format": {"type": "json_object"},
                "thinking": {"type": "enabled" if self.thinking else "disabled"},
                "messages": [{"role": "system", "content": system}, *messages]}
        key = Path(CREDENTIAL).read_text().strip()
        t = time.monotonic()
        d = await asyncio.to_thread(self.https.ask, "POST", RELAY + "/chat/completions", body,
                                    {"authorization": f"Bearer {key}"}, 90)
        choice = d["choices"][0]
        self.last = {"model": self.model, "ms": round((time.monotonic() - t) * 1000),
                     "out": (d.get("usage") or {}).get("completion_tokens")}
        if choice.get("finish_reason") == "length":
            raise RuntimeError("the answer was cut short")
        return choice["message"].get("content") or ""
