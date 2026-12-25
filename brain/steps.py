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
import contextvars
import inspect
import re
import itertools
import traceback
from typing import Any, Awaitable

_END = object()
SOURCES: dict[str, "StepRunner"] = {}  # file name in its compiled code -> the reply; the latest 200
REPLY: contextvars.ContextVar = contextvars.ContextVar("reply", default=None)  # whose code this is
VALUE: contextvars.ContextVar = contextvars.ContextVar("value", default=False)  # fetching a value for a sentence
_number = itertools.count(1)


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
    token = VALUE.set(True)
    try:
        return asyncio.ensure_future(_maybe(coro))
    finally:
        VALUE.reset(token)


async def gather(*things) -> list:
    """All of them at the same time; their results in this order."""
    return list(await asyncio.gather(*map(_maybe, things)))


async def any_of(*things):
    """The first that is done; the others are ended."""
    tasks = [asyncio.ensure_future(_maybe(t)) for t in things]
    try:
        for t in asyncio.as_completed(tasks):
            try:
                return await t
            except Exception as e:  # noqa: BLE001 - another may still make it
                error = e
        raise error
    finally:
        for t in tasks:
            t.cancel()


async def _with(use, *waited):
    return use(*[await v for v in waited])


def _calls(node: ast.AST):
    """Every call that is sure to be made when this runs."""
    if isinstance(node, (ast.Lambda, ast.IfExp, ast.BoolOp, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        return
    if isinstance(node, ast.Call):
        yield node
    for child in ast.iter_child_nodes(node):
        yield from _calls(child)


class _Lift(ast.NodeTransformer):
    """Takes the awaits out of an expression: (await w).humidity is `w` to wait for, and a use of it."""

    def __init__(self):
        self.waited: list[ast.expr] = []

    def visit_Await(self, node: ast.Await) -> ast.AST:
        self.waited.append(node.value)
        return ast.Name(f"_w{len(self.waited)}", ast.Load())

    def _leave(self, node: ast.AST) -> ast.AST:
        return node  # may not run at all, or many times: not ours to start
    visit_Lambda = visit_IfExp = visit_BoolOp = visit_ListComp = visit_SetComp = visit_DictComp = visit_GeneratorExp = _leave


def _loading(expr: ast.expr) -> ast.expr:
    """A value in a sentence starts to load now and is waited for only when its turn comes."""
    if isinstance(expr, ast.Await):
        return ast.Call(ast.Name("_spawn", ast.Load()), [expr.value], [])
    if not _awaits(expr):
        return expr
    lift = _Lift()
    use = lift.visit(expr)
    if _awaits(use) or any(map(_awaits, lift.waited)):
        return _put_back(use, lift.waited)  # waited for in place
    names = ast.arguments([], [ast.arg(f"_w{i + 1}") for i in range(len(lift.waited))], None, [], [], None, [])
    start = [ast.Call(ast.Name("_spawn", ast.Load()), [w], []) for w in lift.waited]
    return ast.Call(ast.Name("_spawn", ast.Load()), [ast.Call(ast.Name("_with", ast.Load()), [ast.Lambda(names, use), *start], [])], [])


def _put_back(use: ast.expr, waited: list[ast.expr]) -> ast.expr:
    class Back(ast.NodeTransformer):
        def visit_Name(self, node: ast.Name) -> ast.AST:
            n = node.id[2:]
            return ast.Await(waited[int(n) - 1]) if node.id.startswith("_w") and n.isdigit() else node
    return Back().visit(use)


def _speech_parts(js: ast.JoinedStr) -> list[ast.expr]:
    parts: list[ast.expr] = []
    for v in js.values:
        if isinstance(v, ast.Constant):
            parts.append(v)
            continue
        expr = _loading(v.value)
        spec: ast.expr = v.format_spec or ast.Constant("")
        parts.append(ast.Tuple([expr, ast.Constant(v.conversion), spec], ast.Load()))
    return parts


def _awaits(node: ast.AST) -> bool:
    """An await of its own, not one of a function inside it."""
    inner = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
    return any(isinstance(n, ast.Await) or not isinstance(n, inner) and _awaits(n) for n in ast.iter_child_nodes(node))


class _SayRewriter(ast.NodeTransformer):
    """Also mends what the small model gets wrong: a plain `def` with an await in it, and its call without one."""

    def __init__(self, ns: dict | None = None):
        self.ns, self.made = ns or {}, set()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self.generic_visit(node)
        if not _awaits(node):
            return node
        self.made.add(node.name)
        return ast.copy_location(ast.AsyncFunctionDef(**dict(ast.iter_fields(node))), node)

    def visit_Expr(self, node: ast.Expr) -> ast.AST:
        self.generic_visit(node)
        call = node.value
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and (
                call.func.id in self.made or asyncio.iscoroutinefunction(self.ns.get(call.func.id))):
            node.value = ast.Await(call)
        return node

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


def rewrite(tree: ast.AST, ns: dict | None = None) -> ast.AST:
    return ast.fix_missing_locations(_SayRewriter(ns).visit(tree))


# A statement that opens with robot.say and a string literal, while it is typed.
_LIVE_SAY = re.compile(r"""^(?P<aw>await\s+)?robot\.say\(\s*(?P<f>[fF]?)(?P<q>"|')""")
_MORE = re.compile(r"\b(say|sleep)\(")
_CONTINUATION = re.compile(r"^(else|elif|except|finally|case)\b|^[)\]}]")
_FENCE = re.compile(r"^\s*```")
_WRAPPED = re.compile(r"\s*(<tool_call>|<function=|</(tool_call|function|parameter|invoke)>|`[^`]+`\s*$)")


def _unwrapped(line: str) -> str:
    """The model sometimes writes its code as a tool call. Taken out when the code in it is whole; else left, to be reported."""
    if not _WRAPPED.match(line):
        return line
    code = re.sub(r"<tool_call>|<function=|</[\w.]+>", "", line).strip().strip("`")
    return code if not code or "(" in code or code == "pass" else line
_PROSE = re.compile(r"[A-Z][\w']*,? [\w']+[^=()\[\]{}\n]*(\n|$)")  # a sentence where code should be


LOOKUP = re.compile(r"\b(weather|web\.\w+)\(")


def unused_lookups(code: str) -> list[str]:
    """Variables a reply filled with something it looked up, and never read."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return []
    read = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    names = [t.id for s in tree.body if isinstance(s, ast.Assign) and LOOKUP.search(ast.unparse(s.value))
             for target in s.targets for t in ast.walk(target) if isinstance(t, ast.Name)]
    return [n for n in dict.fromkeys(names) if n not in read]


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
        self.file = f"<step {next(_number)}>"
        SOURCES[self.file] = self
        if len(SOURCES) > 200:
            del SOURCES[next(iter(SOURCES))]
        self.at = 1  # the line of self.code it is at; where in a function: running.py
        self.lines = 0  # lines handed over before the present chunk
        self.ends: list[int] = []  # the lines of what is in self.speaking
        self.cut = False
        self.under_way = ("", 0)  # the statement it is in, and its last line
        self.over = 0  # the last line of what is behind it
        self.left = ("", "")  # when it was cut: what was under way, what had not run
        self.ran = 0  # top-level statements run so far
        self.ns["print"] = self._print
        self.ns.setdefault("Speech", Speech)
        self.ns.setdefault("_spawn", _spawn)
        self.ns.setdefault("_with", _with)
        self.ns.setdefault("gather", gather)
        self.ns.setdefault("any_of", any_of)
        self.ns.setdefault("_maybe", _maybe)

    def _print(self, *args, sep=" ", **_):
        self.printed.append(sep.join(a.in_full() if hasattr(a, "in_full") else str(a) for a in args)[:2000])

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
            self.code += _unwrapped(line) + "\n"
        self._queue_complete(final=False)
        self._live_say(self.code[self.done_upto:] + ("" if _FENCE.match(self.buf) else self.buf))

    def finish(self) -> None:
        if self.buf and not _FENCE.match(self.buf):
            self.code += _unwrapped(self.buf) + "\n"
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
            self._look_ahead(chunk)
            if final:
                self._queue_complete(final)  # what is left, if it does not parse, must be reported
            return
        if final:  # never parsed: report it, unless only the last bracket was forgotten
            self.done_upto += len(pending)
            for closed in (pending.rstrip() + end for end in (")", "])", "})")):
                try:
                    ast.parse(closed)
                except SyntaxError:
                    continue
                pending = closed + "\n"
                break
            self.queue.put_nowait(pending)

    def _look_ahead(self, chunk: str) -> None:
        """Lookups start as soon as they are typed, all at the same time, while the lines before them still run.
        Their own line then finds them under way (Web._look)."""
        if self.errors:
            return
        for stmt in ast.parse(chunk).body:
            if not isinstance(stmt, (ast.Assign, ast.Expr)) or (ast.get_source_segment(chunk, stmt) or "").strip() in self.before:
                continue  # in an if or a loop it may never be reached
            for call in _calls(stmt):
                f, fn = call.func, None
                if isinstance(f, ast.Name):
                    fn = self.ns.get(f.id)
                elif isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                    fn = getattr(self.ns.get(f.value.id), f.attr, None)
                if getattr(fn, "__name__", "") not in getattr(getattr(fn, "__self__", None), "AHEAD", ()):
                    continue
                try:
                    fn(*map(ast.literal_eval, call.args), **{k.arg: ast.literal_eval(k.value) for k in call.keywords})
                except (ValueError, TypeError):
                    pass  # made from something not known yet, or wrong: its own line will tell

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
        REPLY.set(self)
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
            self.over = self.under_way[1]
        for speech, self.at in zip(self.speaking, self.ends):
            try:
                await speech
            except Exception as e:  # noqa: BLE001
                self._failed(e)

    def _failed(self, e: Exception) -> None:
        tb = traceback.extract_tb(e.__traceback__)
        where = next((f"line {f.lineno}: {f.line}" for f in reversed(tb) if f.filename in SOURCES), "")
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
            self.ends.append(self.at)

    async def _run_chunk(self, chunk: str) -> None:
        above = self.lines
        self.lines += chunk.count("\n")
        try:
            tree = ast.parse(chunk, self.file)
        except SyntaxError as e:
            if _PROSE.match(chunk.strip()):
                self.errors.append("nobody heard that: you wrote words, not code. If they were meant to be heard, "
                                   f"robot.say(...) them: {chunk.strip()[:120]}")
            else:
                self.errors.append(f"SyntaxError: {e.msg} in: {chunk.strip()[:120]}")
            return
        for stmt in tree.body:
            self.over = self.under_way[1]
            self.at = above + stmt.lineno
            end = stmt.end_lineno
            self.under_way = ("" if self._is_say(stmt) else ast.get_source_segment(chunk, stmt) or "", above + end)  # a sentence cut off: Robot.said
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
                code = compile(ast.increment_lineno(call, above), self.file, "eval", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
                speech = eval(code, self.ns)  # noqa: S307
                if code.co_flags & inspect.CO_COROUTINE:  # its words had to be waited for
                    speech = await speech
                await self._heard_out(_spawn(speech), "".join(chunk.splitlines(keepends=True)[end:]))
                self.ran += 1
                continue
            mod = rewrite(ast.Module([stmt], []), self.ns)
            code = compile(ast.increment_lineno(mod, above), self.file, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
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

    async def _eval(self, tree: ast.Expression):
        code = compile(tree, self.file, "eval", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT)
        value = eval(code, self.ns)  # noqa: S307
        return await value if code.co_flags & inspect.CO_COROUTINE else value

    async def _finish_live(self, stmt: ast.stmt, chunk: str) -> None:
        live, self.live = self.live, None
        call = stmt.value.value if isinstance(stmt.value, ast.Await) else stmt.value
        arg = call.args[0]
        spoken = live["spoken"]
        if isinstance(arg, ast.JoinedStr):
            parts = _speech_parts(arg)
            exprs = ast.Expression(ast.List(parts, ast.Load()))
            values = await self._eval(ast.fix_missing_locations(exprs))
        else:
            values = [await self._eval(ast.Expression(arg))]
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
        if not self.cut and not self.task.done():
            now, end = self.under_way if self.under_way[1] > self.over else ("", self.over)
            rest = self.code.splitlines()[end:]
            self.left = now.strip(), "\n".join(x for x in rest if x.strip() and not x.startswith("#")).strip()
        self.cut = not self.task.done()
        self.task.cancel()
        for speech in self.speaking:
            speech.cancel()
        if self.live:
            self.live["task"].cancel()
            self.live = None
