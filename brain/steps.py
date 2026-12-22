"""Run the brain's code while the LLM is still writing it.

The LLM's reply is plain async Python against a `robot` object (no tool_use: the
gateway sends tool JSON in one piece, but text token by token). `StepRunner`:

  * executes each top-level statement as soon as it is complete, in order, in one
    persistent namespace (like a notebook kernel: helpers defined in one turn are
    there in the next);
  * rewrites `<x>.say(f"... {await v()} ...")` so literal text is spoken at once,
    every `{await ...}` starts immediately and is spliced in when it resolves;
  * waits at `await robot.say(...)` only while more speech (or a sleep) is to come, so that each part of a
    story keeps its own movement; what follows the last sentence starts along with it;
  * starts speaking a leading `robot.say("...` while the string is still being
    generated (only when nothing is executing ahead of it, to keep order).

Works on Python 3.11 (the lamp's).
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import re
import traceback
from typing import Any, Awaitable

_END = object()


class Speech:
    """An utterance whose parts may still be arriving or loading.

    Parts are str, awaitables (spliced in when they resolve) or
    (value_or_awaitable, conversion, format_spec) tuples from f-strings.
    """

    def __init__(self, parts: list | None = None, live: bool = False):
        self._q: asyncio.Queue = asyncio.Queue()
        self.text_so_far = ""
        for p in parts or []:
            self._q.put_nowait(p)
        if not live:
            self._q.put_nowait(_END)

    def push(self, part) -> None:
        self._q.put_nowait(part)

    def close(self) -> None:
        self._q.put_nowait(_END)

    async def chunks(self):
        while (part := await self._q.get()) is not _END:
            if isinstance(part, str):
                text = part
            else:
                value, conversion, spec = part if isinstance(part, tuple) else (part, -1, "")
                if inspect.isawaitable(value):
                    value = await value
                if conversion == ord("r"):
                    value = repr(value)
                elif conversion == ord("a"):
                    value = ascii(value)
                text = format(value, spec)
            if text:
                self.text_so_far += text
                yield text

    async def text(self) -> str:
        return "".join([c async for c in self.chunks()])


async def _value(v):
    return v


def _maybe(v) -> Awaitable:
    """`await` on something that is already done is harmless, not an error."""
    return v if inspect.isawaitable(v) else _value(v)


def _spawn(coro: Awaitable) -> asyncio.Future:
    return asyncio.ensure_future(_maybe(coro))


def _speech_parts(js: ast.JoinedStr) -> list[ast.expr]:
    parts: list[ast.expr] = []
    for v in js.values:
        if isinstance(v, ast.Constant):
            parts.append(v)
            continue
        expr = v.value
        if isinstance(expr, ast.Await):  # start now, wait later
            expr = ast.Call(ast.Name("_spawn", ast.Load()), [expr.value], [])
        spec: ast.expr = v.format_spec or ast.Constant("")
        parts.append(ast.Tuple([expr, ast.Constant(v.conversion), spec], ast.Load()))
    return parts


class _SayRewriter(ast.NodeTransformer):
    def visit_Await(self, node: ast.Await) -> ast.AST:
        self.generic_visit(node)
        node.value = ast.Call(ast.Name("_maybe", ast.Load()), [node.value], [])
        return node

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        if (isinstance(node.func, ast.Attribute) and node.func.attr == "say"
                and node.args and isinstance(node.args[0], ast.JoinedStr)):
            node.args[0] = ast.Call(ast.Name("Speech", ast.Load()),
                                    [ast.List(_speech_parts(node.args[0]), ast.Load())], [])
        return node


def rewrite(tree: ast.AST) -> ast.AST:
    return ast.fix_missing_locations(_SayRewriter().visit(tree))


# A statement that opens with robot.say and a string literal, while it is typed.
_LIVE_SAY = re.compile(r"""^(?P<aw>await\s+)?robot\.say\(\s*(?P<f>[fF]?)(?P<q>"|')""")
_MORE = re.compile(r"\b(say|sleep)\(")
_CONTINUATION = re.compile(r"^(else|elif|except|finally|case)\b|^[)\]}]")
_FENCE = re.compile(r"^\s*```")
_PROSE = re.compile(r"[A-Z][\w']*,? [\w']+[^=()\[\]{}\n]*(\n|$)")  # a sentence where code should be


class StepRunner:
    """Feed it the LLM's text as it streams; it runs statements as they complete."""

    def __init__(self, ns: dict, robot, on_source=None, before: list[str] | None = None):
        """before: what the replies before this one ran for the same event; the very same action is not done again."""
        self.before = before or []
        self.did: list[str] = []  # the actions of this reply
        self.repeated: list[str] = []  # and those left out as repeats
        self.fed = asyncio.Event()  # the whole reply is here
        self.speaking: list[asyncio.Future] = []  # sentences not waited for, only at the very end
        self.ns = ns
        self.robot = robot
        self.on_source = on_source  # called with (name, source) for each def/class
        self.buf = ""
        self.code = ""  # all code seen (fences removed), for the transcript
        self.done_upto = 0  # offset in self.code of the first not-yet-queued line
        self.queue: asyncio.Queue = asyncio.Queue()
        self.task = asyncio.ensure_future(self._exec_loop())
        self.busy = False
        self.errors: list[str] = []
        self.notes: list[str] = []
        self.live: dict | None = None  # the say being spoken while it is typed
        self.closed = False  # a closing fence was seen: ignore the rest
        self.printed: list[str] = []  # print() output: shown to the brain in a follow-up turn
        self.ran = 0  # top-level statements run so far
        self.ns["print"] = self._print
        self.ns.setdefault("Speech", Speech)
        self.ns.setdefault("_spawn", _spawn)
        self.ns.setdefault("_maybe", _maybe)

    def _print(self, *args, sep=" ", **_):
        self.printed.append(sep.join(map(str, args))[:2000])

    # ---- feeding -------------------------------------------------------
    def feed(self, text: str) -> None:
        if self.closed:
            return
        self.buf += text
        *lines, self.buf = self.buf.split("\n")
        for line in lines:
            if _FENCE.match(line):
                if self.code.strip():  # a closing fence: the code is over, prose may follow
                    self.closed = True
                    self.buf = ""
                    break
                continue
            self.code += line + "\n"
        self._queue_complete(final=False)
        self._live_say(self.code[self.done_upto:] + ("" if _FENCE.match(self.buf) else self.buf))

    def finish(self) -> None:
        if self.buf and not _FENCE.match(self.buf):
            self.code += self.buf + "\n"
        self.buf = ""
        self._queue_complete(final=True)
        self.queue.put_nowait(_END)
        self.fed.set()

    def _queue_complete(self, final: bool) -> None:
        pending = self.code[self.done_upto:]
        if not pending.strip():
            return
        lines = pending.splitlines(keepends=True)
        # candidate cut points: lines that start a new top-level statement
        cuts = [i for i, l in enumerate(lines) if i > 0 and l[:1] not in (" ", "\t", "\n", "#", "")
                and not _CONTINUATION.match(l)]
        if final:
            cuts.append(len(lines))
        for cut in reversed(cuts):
            chunk = "".join(lines[:cut])
            try:
                ast.parse(chunk)
            except SyntaxError:
                continue
            self.done_upto += len(chunk)
            self.queue.put_nowait(chunk)
            return
        if final:  # never parsed: report it
            self.done_upto += len(pending)
            self.queue.put_nowait(pending)

    # ---- speaking while typed ---------------------------------------------
    def _live_say(self, tail: str) -> None:
        if self.live is None:
            if self.busy or not self.queue.empty():
                return
            m = _LIVE_SAY.match(tail.lstrip("\n"))
            new = tail.strip()
            if not m or any(b.startswith(new) or new.startswith(b) for b in self.before):  # so far word for word what was said before
                return
            speech = Speech(live=True)
            self.live = {"speech": speech, "start": len(tail) - len(tail.lstrip("\n")) + m.end(),
                         "spoken": "", "open": True, "quote": m["q"], "f": bool(m["f"]),
                         "task": asyncio.ensure_future(self.robot.say(speech))}
        live = self.live
        if not live["open"]:
            return
        body = tail[live["start"]:]
        stop = len(body)
        for ch in (live["quote"], "\\", "\n") + (("{", "}") if live["f"] else ()):
            i = body.find(ch)
            if i != -1:
                stop = min(stop, i)
        if stop < len(body):
            live["open"] = False  # end of the plain literal: the rest waits for the statement
        new = body[len(live["spoken"]):stop]
        if new:
            live["spoken"] += new
            live["speech"].push(new)

    # ---- executing --------------------------------------------------------
    async def _exec_loop(self) -> None:
        while (chunk := await self.queue.get()) is not _END:
            if self.errors:
                continue  # like a script: stop at the first error
            self.busy = True
            try:
                await self._run_chunk(chunk)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self._failed(e)
            finally:
                self.busy = False
        for speech in self.speaking:
            try:
                await speech
            except Exception as e:  # noqa: BLE001
                self._failed(e)

    def _failed(self, e: Exception) -> None:
        tb = traceback.extract_tb(e.__traceback__)
        where = next((f"line {f.lineno}: {f.line}" for f in reversed(tb) if f.filename == "<step>"), "")
        self.errors.append(f"{type(e).__name__}: {e} {where}".strip()
                           + f" (the {self.ran} statements before it ran; do not repeat them)")

    async def _heard_out(self, speech: asyncio.Future, rest: str) -> None:
        """Wait for a sentence to be said, or only until it is clear that nothing more is said after it."""
        fed = asyncio.ensure_future(self.fed.wait())
        try:
            await asyncio.wait({speech, fed}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            fed.cancel()
        if speech.done() or _MORE.search(rest + "".join(c for c in self.queue._queue if c is not _END)):
            await speech
        else:
            self.speaking.append(speech)

    async def _run_chunk(self, chunk: str) -> None:
        try:
            tree = ast.parse(chunk, "<step>")
        except SyntaxError as e:
            if _PROSE.match(chunk.strip()):
                self.errors.append("nobody heard that: you wrote words, not code. If they were meant to be heard, "
                                   f"robot.say(...) them: {chunk.strip()[:120]}")
            else:
                self.errors.append(f"SyntaxError: {e.msg} in: {chunk.strip()[:120]}")
            return
        for stmt in tree.body:
            if self.live is not None and self._is_say(stmt):
                self.did.append((ast.get_source_segment(chunk, stmt) or "").strip())
                await self._finish_live(stmt, chunk)
                self.ran += 1
                continue
            first = min([d.lineno for d in getattr(stmt, "decorator_list", [])] + [stmt.lineno])
            src = "".join(chunk.splitlines(keepends=True)[first - 1:stmt.end_lineno]).rstrip()
            if isinstance(stmt, ast.Expr):
                if src.strip() in self.before:
                    self.repeated.append(src.strip())
                    continue
                self.did.append(src.strip())
            if self._is_say(stmt) and isinstance(stmt.value, ast.Await):
                call = rewrite(ast.Expression(stmt.value.value))
                code = compile(call, "<step>", "eval", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
                speech = eval(code, self.ns)  # noqa: S307
                if code.co_flags & inspect.CO_COROUTINE:  # its words had to be waited for
                    speech = await speech
                await self._heard_out(_spawn(speech), "".join(chunk.splitlines(keepends=True)[stmt.end_lineno:]))
                self.ran += 1
                continue
            mod = rewrite(ast.Module([stmt], []))
            code = compile(mod, "<step>", "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
            result = eval(code, self.ns)  # noqa: S307 - the brain's own code
            if inspect.isawaitable(result):
                await result
            self.ran += 1
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and self.on_source:
                self.on_source(stmt.name, src)

    def _is_say(self, stmt: ast.stmt) -> bool:
        call = stmt.value if isinstance(stmt, ast.Expr) else None
        if isinstance(call, ast.Await):
            call = call.value
        return (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and call.func.attr == "say" and bool(call.args))

    async def _finish_live(self, stmt: ast.stmt, chunk: str) -> None:
        live, self.live = self.live, None
        call = stmt.value.value if isinstance(stmt.value, ast.Await) else stmt.value
        arg = call.args[0]
        spoken = live["spoken"]
        if isinstance(arg, ast.JoinedStr):
            parts = _speech_parts(arg)
            exprs = ast.Expression(ast.List(parts, ast.Load()))
            values = eval(compile(ast.fix_missing_locations(exprs), "<step>", "eval"), self.ns)
        else:
            values = [eval(compile(ast.Expression(arg), "<step>", "eval"), self.ns)]
        for v in values:  # drop what was already said from the leading literal text
            if spoken and isinstance(v, str):
                cut = min(len(spoken), len(v))
                v, spoken = v[cut:], spoken[cut:]
                if not v:
                    continue
            live["speech"].push(v)
        live["speech"].close()
        if isinstance(stmt.value, ast.Await):
            await self._heard_out(live["task"], "".join(chunk.splitlines(keepends=True)[stmt.end_lineno:]))

    async def wait(self) -> None:
        await asyncio.shield(self.task)

    def cancel(self) -> None:
        self.task.cancel()
        for speech in self.speaking:
            speech.cancel()
        if self.live:
            self.live["task"].cancel()
            self.live = None
