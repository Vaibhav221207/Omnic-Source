"""Where a run's output goes: a terminal for people, or JSON lines for tools.

The engine reports what happens through a "sink". Two sinks exist:

* TextSink prints program output with a language label on each line, and
  errors in a `file:line:` form that terminals and editors can jump to.
* EventSink prints one JSON object per line (`omnic run --events`), the
  documented `omnic.run/1` stream that Omnic Studio reads.
"""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from omnic import INTERFACE_VERSION, __version__
from omnic.adapters import Registry
from omnic.adapters.base import BlockError
from omnic.plan import Block, Plan
from omnic.report import problem_json, problem_text

RUN_SCHEMA = f"omnic.run/{INTERFACE_VERSION}"


def _safe_write(stream: TextIO, text: str) -> None:
    """Write text even when the console cannot show some characters."""
    try:
        stream.write(text)
    except UnicodeEncodeError:
        encoding = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(encoding, "backslashreplace").decode(encoding))
    stream.flush()


class Sink:
    """Base class: every method does nothing."""

    def start(self, plan: Plan) -> None: ...
    def not_runnable(self, plan: Plan) -> None: ...
    def block_start(self, block: Block) -> None: ...
    def output(self, block: Block, stream: str, text: str) -> None: ...
    def background(self, language: str | None, stream: str, text: str) -> None:
        """Output that does not belong to the running block (timers, servers)."""
    def still_running(self, plan: Plan, languages: list[str]) -> None:
        """The last block is done but a runtime still has work to do."""
    def block_end(self, block: Block, ok: bool, seconds: float) -> None: ...
    def failure(self, plan: Plan, block: Block | None, language: str | None, error: BlockError) -> None: ...
    def end(self, exit_code: int) -> None: ...


class TextSink(Sink):
    def __init__(self, registry: Registry, *, labels: bool = True,
                 out: TextIO | None = None, err: TextIO | None = None) -> None:
        self._registry = registry
        self._labels = labels
        self._out = out or sys.stdout
        self._err = err or sys.stderr
        # Unfinished lines, per (language, stream), waiting for their newline.
        self._partial: dict[tuple[str, str], str] = {}

    def start(self, plan: Plan) -> None:
        for problem in plan.warnings:
            _safe_write(self._err, problem_text(problem, plan.file) + "\n")
        predicted = [problem.line for problem in plan.notices if problem.kind == "predicted"]
        if predicted:
            lines = ", ".join(str(line) for line in predicted)
            plural = "s" if len(predicted) > 1 else ""
            _safe_write(self._err, (
                f"{plan.file}: note: predicted the language of line{plural} {lines} from nearby code. "
                "`omnic inspect` shows why; a tag changes it.\n"
            ))

    def not_runnable(self, plan: Plan) -> None:
        for problem in plan.problems:
            _safe_write(self._err, problem_text(problem, plan.file) + "\n")
        _safe_write(self._err, "Nothing was run.\n")

    def _target(self, stream: str) -> TextIO:
        return self._out if stream == "stdout" else self._err

    def _write(self, language: str, stream: str, text: str) -> None:
        if not self._labels:
            _safe_write(self._target(stream), text)
            return
        # Label whole lines only; keep an unfinished line until it completes.
        key = (language, stream)
        pending = self._partial.get(key, "") + text
        *complete, rest = pending.split("\n")
        self._partial[key] = rest
        if complete:
            label = f"[{language}] "
            _safe_write(self._target(stream), "".join(f"{label}{line}\n" for line in complete))

    def _flush(self) -> None:
        for (language, stream), rest in self._partial.items():
            if rest:
                _safe_write(self._target(stream), f"[{language}] {rest}\n")
        self._partial.clear()

    def output(self, block: Block, stream: str, text: str) -> None:
        self._write(block.language, stream, text)

    def background(self, language: str | None, stream: str, text: str) -> None:
        self._write(language or "omnic", stream, text)

    def still_running(self, plan: Plan, languages: list[str]) -> None:
        self._flush()
        _safe_write(self._err, (
            f"{plan.file}: note: the program is still running (for example a server or a timer). "
            "Press Ctrl+C to stop it.\n"
        ))

    def block_end(self, block: Block, ok: bool, seconds: float) -> None:
        self._flush()

    def end(self, exit_code: int) -> None:
        self._flush()

    def failure(self, plan: Plan, block: Block | None, language: str | None, error: BlockError) -> None:
        self._flush()
        if error.kind == "interrupted":
            _safe_write(self._err, f"{plan.file}: stopped.\n")
            return
        line = error.line or (block.start_line if block else 1)
        where = f"{plan.file}:{line}"
        name = self._registry.get(language).display_name if language else "Omnic"
        text = f"{where}: error in {name} block: {error.message}\n" if block else f"{where}: error: {error.message}\n"
        for frame in error.trace:
            inside = f" in {frame.function}" if frame.function else ""
            text += f"    line {frame.line}{inside}\n"
        if error.kind in ("runtime", "shared", "exit", "timeout"):
            text += "Later blocks were not run.\n"
        _safe_write(self._err, text)


class EventSink(Sink):
    def __init__(self, out: TextIO | None = None) -> None:
        self._out = out or sys.stdout

    def _emit(self, event: dict[str, Any]) -> None:
        self._out.write(json.dumps(event, ensure_ascii=True) + "\n")
        self._out.flush()

    def start(self, plan: Plan) -> None:
        self._emit({
            "event": "start", "schema": RUN_SCHEMA, "omnic_version": __version__,
            "file": plan.file, "mode": "permissive" if plan.permissive else "strict",
            "blocks": len(plan.blocks),
            "warnings": [problem_json(problem) for problem in plan.warnings],
            "notices": [problem_json(problem) for problem in plan.notices],
        })

    def not_runnable(self, plan: Plan) -> None:
        self._emit({
            "event": "not_runnable", "schema": RUN_SCHEMA, "omnic_version": __version__,
            "file": plan.file,
            "problems": [problem_json(problem) for problem in plan.problems],
        })

    def block_start(self, block: Block) -> None:
        self._emit({
            "event": "block_start", "index": block.index, "language": block.language,
            "start_line": block.start_line, "end_line": block.end_line,
        })

    def output(self, block: Block, stream: str, text: str) -> None:
        self._emit({
            "event": "output", "index": block.index, "language": block.language,
            "stream": stream, "text": text,
        })

    def background(self, language: str | None, stream: str, text: str) -> None:
        self._emit({"event": "output", "index": None, "language": language,
                    "stream": stream, "text": text})

    def still_running(self, plan: Plan, languages: list[str]) -> None:
        self._emit({"event": "serving", "languages": languages})

    def block_end(self, block: Block, ok: bool, seconds: float) -> None:
        self._emit({"event": "block_end", "index": block.index, "ok": ok,
                    "seconds": round(seconds, 3)})

    def failure(self, plan: Plan, block: Block | None, language: str | None, error: BlockError) -> None:
        self._emit({
            "event": "error", "kind": error.kind, "language": language,
            "index": block.index if block else None,
            "file": plan.file,
            "line": error.line or (block.start_line if block else None),
            "column": error.column,
            "message": error.message,
            "trace": [{"line": frame.line, "function": frame.function} for frame in error.trace],
        })

    def end(self, exit_code: int) -> None:
        self._emit({"event": "end", "exit_code": exit_code, "ok": exit_code == 0})
