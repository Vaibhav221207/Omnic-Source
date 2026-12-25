"""A third, deliberately different language adapter used only by tests.

"Tally" is a toy language with one instruction per line:

    set KEY NUMBER     store a number in shared
    add KEY NUMBER     add to a shared number
    say WORDS...       print the words
    fail WORDS...      stop with an error

It exists to check that the core works with an adapter that is unlike the
Python and JavaScript ones:

* no separate process and no JSON-lines protocol (the worker runs in-process);
* no state between blocks (`persistent_state` is False);
* a "build" step that writes an artifact into the run's scratch directory
  (`needs_build` is True), which Omnic must delete afterwards.
"""

from __future__ import annotations

import re

from omnic.adapters.base import (
    Analysis,
    BlockError,
    BlockRequest,
    BlockResult,
    LanguageAdapter,
    OutputSink,
    RuntimeStatus,
    SyntaxCheck,
    Worker,
    WorkerContext,
)

LINE = re.compile(r"^(set|add) [A-Za-z_]+ -?\d+$|^(say|fail) .+$")


class TallyWorker(Worker):
    def __init__(self, context: WorkerContext) -> None:
        self.context = context
        self.closed = 0
        self.builds = 0

    def run_block(self, request: BlockRequest, timeout: float, emit: OutputSink) -> BlockResult:
        self.builds += 1
        artifact = self.context.scratch_dir / f"tally-build-{self.builds}.txt"
        artifact.write_text(request.code, encoding="utf-8")  # the "compiled" program
        store = dict(request.store)
        for offset, line in enumerate(artifact.read_text(encoding="utf-8").split("\n")):
            words = line.split()
            if not words:
                continue
            if words[0] == "set":
                store[words[1]] = int(words[2])
            elif words[0] == "add":
                if words[1] not in store:
                    return BlockResult(error=BlockError(
                        "runtime", f"TallyError: no entry named {words[1]}",
                        line=request.line + offset,
                    ))
                store[words[1]] += int(words[2])
            elif words[0] == "say":
                emit("stdout", " ".join(words[1:]) + "\n")
            elif words[0] == "fail":
                return BlockResult(error=BlockError(
                    "runtime", "TallyError: " + " ".join(words[1:]), line=request.line + offset,
                ))
        return BlockResult(store=store)

    def close(self) -> BlockError | None:
        self.closed += 1
        return None


class TallyAdapter(LanguageAdapter):
    name = "tally"
    aliases = ("tl",)
    display_name = "Tally"
    tag_marker = ";;"
    requirements = "Nothing to install; Tally exists only for Omnic's own tests."
    persistent_state = False
    needs_build = True

    def __init__(self, available: bool = True) -> None:
        self.available = available
        self.workers: list[TallyWorker] = []

    def find_runtime(self) -> RuntimeStatus:
        if self.available:
            return RuntimeStatus(True, executable="(built in)", version="1.0")
        return RuntimeStatus(False, problem="The Tally compiler is not installed.",
                             hint="Install tallyc and reopen the terminal.")

    def analyze(self, code: str) -> Analysis:
        for number, line in enumerate(code.split("\n"), start=1):
            if line.strip() and not LINE.match(line.strip()):
                return Analysis(SyntaxCheck(ok=False, message="unknown instruction", line=number))
        return Analysis(SyntaxCheck(ok=True))

    def start_worker(self, context: WorkerContext) -> Worker:
        worker = TallyWorker(context)
        self.workers.append(worker)
        return worker
