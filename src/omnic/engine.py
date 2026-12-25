"""Run a plan: start workers, run blocks in file order, pass shared data on.

Rules the engine keeps:

* Nothing runs unless the plan has no errors.
* Blocks run one at a time, top to bottom.
* A block's shared data is published only after the block succeeds and the
  data passes validation.
* Plain variables that Python and JavaScript both mention are carried between
  their blocks (see names.py), under the same rule: only after success.
* The first failure stops the program. Later blocks do not run.
* After the last block, the program keeps running while a runtime still has
  work to do (a server listening, a timer waiting, a thread running), until
  that work ends or the user stops it.
* Workers and the scratch directory are always cleaned up, whatever happened.
"""

from __future__ import annotations

import json
import math
import queue
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from omnic.adapters import Registry
from omnic.adapters.base import BlockError, BlockRequest, Links, Worker, WorkerContext
from omnic.defaults import DEFAULT_TIMEOUT_SECONDS
from omnic.errors import (
    EXIT_BLOCK_FAILED,
    EXIT_ENVIRONMENT,
    EXIT_INTERNAL,
    EXIT_INTERRUPTED,
    EXIT_NOT_RUNNABLE,
    EXIT_OK,
    EXIT_TIMEOUT,
    OmnicError,
    SharedValueError,
)
from omnic.names import Names
from omnic.output import Sink
from omnic.plan import Plan
from omnic.protocol import call_changes, checked_changes, parse_error
from omnic.shared import encode_store, validate_store, validate_value

STILL_RUNNING_NOTE_AFTER_SECONDS = 1.0

_EXIT_FOR_KIND = {
    "runtime": EXIT_BLOCK_FAILED,
    "shared": EXIT_BLOCK_FAILED,
    "exit": EXIT_BLOCK_FAILED,
    "timeout": EXIT_TIMEOUT,
    "interrupted": EXIT_INTERRUPTED,
    "crash": EXIT_INTERNAL,
    "protocol": EXIT_INTERNAL,
}


class _Hub:
    """Deals with messages that are not about the block currently running.

    Examples: a JavaScript timer printing while a Python block runs, a server
    logging a request after the last block, a worker reporting that it has
    nothing left to do.

    Everything runs on the main thread except `relay`, which a worker's reader
    thread calls. `lock` guards what both sides change: `calls`, `next_call`,
    `ended` and `relaying`. It is never held while writing to a worker.
    """

    def __init__(self, sink: Sink, registry: Registry, variables: Names) -> None:
        self.sink = sink
        self.variables = variables
        self.registry = registry
        self.workers: dict[str, Worker] = {}  # language name -> worker (shared with the engine)
        # Calls in flight: our id -> (calling worker, its id, target worker, description).
        self.calls: dict[int, tuple[Any, int, Any, str]] = {}
        self.next_call = 0
        self.names: dict[Any, str] = {}  # worker -> language name
        self.failure: tuple[str | None, BlockError] | None = None
        self.drained: set[Any] = set()
        self.ended: set[Any] = set()
        self.lock = threading.Lock()
        self.relaying = True

    def _fail(self, language: str | None, error: BlockError) -> None:
        if self.failure is None:
            self.failure = (language, error)

    def route(self, source: Any, kind: str, payload: Any) -> None:
        language = self.names.get(source)
        if kind == "stderr":
            self.sink.background(language, "stderr", payload)
        elif kind == "stray":
            self.sink.background(language, "stdout", payload)
        elif kind == "eof":
            with self.lock:
                self.ended.add(source)
                waiting = [number for number, entry in self.calls.items() if entry[2] is source]
                orphans = [self.calls.pop(number) for number in waiting]
            for origin, origin_id, _, what in orphans:
                self._answer(origin, origin_id, error=f"{what} did not finish: its runtime stopped.")
            if source not in self.drained:
                self._fail(language, BlockError("crash", source.crash_message()))
        elif kind == "invalid":
            self._fail(language, BlockError(
                "protocol", f"The {source.language} worker sent an invalid reply: {payload}"))
        elif kind == "event":
            name = payload["event"]
            if name == "output":
                self.sink.background(language, payload["stream"], payload["text"])
            elif name == "names":
                changes = checked_changes(payload)
                if changes.error:
                    self._fail(language, changes.error)
                elif language:
                    self.variables.accept_changes(language, 0, changes)
            elif name == "fault":
                self._fail(language, parse_error(payload["error"]))
            elif name == "drained":
                self.drained.add(source)
            elif name == "call":
                self._call(source, payload)
            elif name == "returned":
                self._returned(source, payload)
            # A late "result" for a block that already ended is ignored.

    # ----- calls between languages ------------------------------------------------

    @staticmethod
    def _answer(origin: Any, origin_id: int, *, value: Any = None, error: str | None = None,
                callable_member: bool = False, changes: dict | None = None) -> None:
        if error is None:
            answer = {"op": "returned", "call": origin_id, "ok": True, "value": value}
            if callable_member:
                answer["callable"] = True  # the member read is a method: call it by name
        else:
            answer = {"op": "returned", "call": origin_id, "ok": False, "error": {"message": error}}
        if changes:
            answer.update(changes)
        origin.send(answer)

    def relay(self, source: Any, payload: dict[str, Any]) -> bool:
        """Pass on a call or its answer from the source's reader thread.

        False leaves the message untouched for the main thread (`route`).
        """
        if payload["event"] == "call":
            return self._call(source, payload, direct=True)
        return self._returned(source, payload, direct=True)

    def stop_relaying(self) -> None:
        """The run is ending: leave further calls unanswered while workers close."""
        with self.lock:
            self.relaying = False

    @staticmethod
    def _may_write(source: Any, destination: Any) -> bool:
        """May the thread reading `source` write to `destination` itself?

        A write blocks until the other end reads. If a reader thread blocked
        writing to its own worker, that worker could be blocked writing to it:
        neither would move again. Between two workers the same circle is only
        impossible if one of them keeps reading while it writes.
        """
        flags = [getattr(worker, "reads_while_writing", None) for worker in (source, destination)]
        return destination is not source and None not in flags and any(flags)

    def _call(self, source: Any, payload: dict[str, Any], *, direct: bool = False) -> bool:
        """Pass a call from one runtime to another.

        With `direct` (on a reader thread), only a call that can be handed to
        its target is dealt with; a refusal goes back to the source, so it is
        left to the main thread and False is returned.
        """
        target_name, function = payload["target"], payload["name"]
        handle = payload.get("handle")
        if handle is None:
            what = f"{target_name}.{function}"
        else:
            what = (f"{function} of " if function else "") + f"a live {target_name} object"
        adapter = self.registry.find(target_name)
        target = self.workers.get(adapter.name) if adapter is not None else None
        refusal = None
        arguments: list[Any] = []
        if adapter is None or not adapter.callable:
            refusal = (f"`{what}` cannot be called: "
                       f"{target_name} is not a language whose functions can be called.")
        else:
            not_yet = (f"`{what}` cannot be called yet: no "
                       f"{adapter.display_name} code has run in this program.")
            if target is None or target in self.ended:
                refusal = not_yet
            else:
                try:
                    changes = call_changes(payload)
                    arguments = [
                        validate_value(value, f"argument {position} of {what}")
                        for position, value in enumerate(payload["args"], start=1)
                    ]
                except SharedValueError as problem:
                    refusal = str(problem)
        if direct and (refusal is not None or not self._may_write(source, target)):
            return False
        if refusal is None:
            with self.lock:
                if direct and not self.relaying:
                    return False
                if target in self.ended:  # it stopped while we were checking
                    if direct:
                        return False
                    refusal = not_yet
                else:
                    self.next_call += 1
                    number = self.next_call
                    self.calls[number] = (source, payload["call"], target, f"`{what}`")
        if refusal is not None:
            self._answer(source, payload["call"], error=refusal)
        elif not target.send({"op": "call", "call": number, "name": function, "args": arguments, **changes,
                              **({} if handle is None else {"handle": handle, "use": payload["use"]})}):
            with self.lock:
                unsent = self.calls.pop(number, None) is not None
            if unsent:  # otherwise the target's end already answered it
                if direct:
                    return False
                self._answer(source, payload["call"], error=f"`{what}` could not be reached.")
        return True

    def _returned(self, source: Any, payload: dict[str, Any], *, direct: bool = False) -> bool:
        """Bring the answer to a call back to the runtime that made it."""
        with self.lock:
            entry = self.calls.get(payload["call"])
        if entry is None:
            return True  # already answered
        origin, origin_id, _, what = entry
        if direct and not self._may_write(source, origin):
            return False
        changes = {}
        value, error = None, None
        try:
            changes = call_changes(payload)
            if payload["ok"]:
                value = validate_value(payload["value"], f"the value returned by {what}")
            else:
                error = payload["error"]["message"]
        except SharedValueError as problem:
            error = str(problem)
        with self.lock:
            if direct and not self.relaying:
                return False
            if self.calls.pop(payload["call"], None) is None:
                return True
        self._answer(origin, origin_id, value=value, error=error,
                     callable_member=payload.get("callable") is True, changes=changes)
        return True


def _connect(links: Links | None, new: Worker, workers: list[Worker]) -> None:
    """Tell each runtime that can connect where a runtime that listens is."""
    if links is None:
        return
    for other in workers:
        if other is new:
            continue
        for caller, listener in ((new, other), (other, new)):
            if getattr(caller, "link_role", None) == "connect" and getattr(listener, "listening", False):
                caller.send({"op": "link", "peer": listener.name,
                             "address": links.address(listener.name), "secret": links.secret})


def execute(
    plan: Plan,
    registry: Registry,
    sink: Sink,
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    cancel: threading.Event | None = None,
) -> int:
    """Run the plan and return the process exit code. A timeout of 0 means no limit."""
    if not plan.runnable:
        sink.not_runnable(plan)
        code = EXIT_ENVIRONMENT if plan.missing_runtime else EXIT_NOT_RUNNABLE
        sink.end(code)
        return code

    if timeout is None or timeout <= 0:
        timeout = math.inf
    cancel = cancel or threading.Event()
    scratch = Path(tempfile.mkdtemp(prefix="omnic-"))
    names = Names(plan, registry)
    hub = _Hub(sink, registry, names)
    inbox: queue.Queue = queue.Queue()
    context = WorkerContext(
        file=plan.file, scratch_dir=scratch, cancel=cancel, inbox=inbox, route=hub.route,
        relay=hub.relay,
        peers=tuple(adapter.name for adapter in registry if adapter.callable),
        links=Links.for_this_run(),
    )
    workers: dict[str, Worker] = hub.workers
    store: dict[str, Any] = {}
    exit_code = EXIT_OK

    def pump() -> None:
        """Handle everything that arrived while nobody was listening."""
        while True:
            try:
                source, kind, payload = inbox.get_nowait()
            except queue.Empty:
                return
            hub.route(source, kind, payload)

    def background_failure() -> int | None:
        pump()
        if hub.failure is None:
            return None
        language, error = hub.failure
        sink.failure(plan, None, language, error)
        return _EXIT_FOR_KIND.get(error.kind, EXIT_INTERNAL)

    sink.start(plan)
    try:
        for block in plan.blocks:
            failed = background_failure()
            if failed is not None:
                exit_code = failed
                break
            if cancel.is_set():
                sink.failure(plan, block, block.language,
                             BlockError("interrupted", "Stopped on request.", line=block.start_line))
                exit_code = EXIT_INTERRUPTED
                break
            adapter = registry.get(block.language)
            if block.language not in workers:
                try:
                    worker = adapter.start_worker(context)
                except OmnicError as error:
                    sink.failure(plan, block, block.language,
                                 BlockError("crash", str(error), line=block.start_line))
                    exit_code = EXIT_INTERNAL
                    break
                workers[block.language] = worker
                hub.names[worker] = block.language
                _connect(context.links, worker, list(workers.values()))
            sink.block_start(block)
            started = time.monotonic()
            prepared = names.prepare(block)
            if isinstance(prepared, BlockError):  # a variable this block needs cannot cross
                sink.block_end(block, False, time.monotonic() - started)
                sink.failure(plan, block, block.language, prepared)
                exit_code = _EXIT_FOR_KIND.get(prepared.kind, EXIT_INTERNAL)
                break
            request = BlockRequest(
                code=block.code,
                file=plan.file,
                line=block.start_line,
                # A private copy: a worker must not be able to change the
                # coordinator's data except by returning a result.
                store=json.loads(json.dumps(store)),
                **prepared._asdict(),
            )
            result = workers[block.language].run_block(
                request, timeout, lambda stream, text, b=block: sink.output(b, stream, text)
            )
            if hub.failure is not None and result.error is not None:
                # A fault in another runtime interrupted this block. Keep
                # the original language and call site in the diagnostic.
                sink.block_end(block, False, time.monotonic() - started)
                language, error = hub.failure
                sink.failure(plan, None, language, error)
                exit_code = _EXIT_FOR_KIND.get(error.kind, EXIT_INTERNAL)
                break
            error = result.error
            if error is None:
                try:
                    new_store = validate_store(result.store)
                    encode_store(new_store)
                    store = new_store
                    names.accept(block, result)
                except SharedValueError as problem:
                    error = BlockError("shared", str(problem), line=block.start_line)
            sink.block_end(block, error is None, time.monotonic() - started)
            if error is not None:
                if error.line is None and error.kind in ("timeout", "shared", "runtime", "exit"):
                    error = BlockError(error.kind, error.message, block.start_line,
                                       error.column, error.trace)
                sink.failure(plan, block, block.language, error)
                exit_code = _EXIT_FOR_KIND.get(error.kind, EXIT_INTERNAL)
                break
        if exit_code == EXIT_OK:
            exit_code = _wait_until_done(plan, sink, hub, inbox, workers, cancel)
    except KeyboardInterrupt:
        cancel.set()
        sink.failure(plan, None, None, BlockError("interrupted", "Interrupted."))
        exit_code = EXIT_INTERRUPTED
    finally:
        hub.stop_relaying()
        for language, worker in workers.items():
            try:
                late_error = worker.close()
            except Exception as error:  # cleanup must reach every worker
                late_error = BlockError("crash", f"Cleanup failed: {error}")
            if late_error is not None and exit_code == EXIT_OK:
                sink.failure(plan, None, language, late_error)
                exit_code = _EXIT_FOR_KIND.get(late_error.kind, EXIT_INTERNAL)
        shutil.rmtree(scratch, ignore_errors=True)
    sink.end(exit_code)
    return exit_code


def _wait_until_done(plan: Plan, sink: Sink, hub: _Hub, inbox: queue.Queue,
                     workers: dict[str, Worker], cancel: threading.Event) -> int:
    """After the last block: keep going while any runtime still has work to do."""
    waiting = {worker for worker in workers.values() if worker.finish()}
    started = time.monotonic()
    announced = False
    while True:
        if hub.failure is not None:
            language, error = hub.failure
            sink.failure(plan, None, language, error)
            return _EXIT_FOR_KIND.get(error.kind, EXIT_INTERNAL)
        waiting -= hub.drained | hub.ended
        if not waiting:
            return EXIT_OK
        if cancel.is_set():
            sink.failure(plan, None, None, BlockError("interrupted", "Stopped on request."))
            return EXIT_INTERRUPTED
        if not announced and time.monotonic() - started > STILL_RUNNING_NOTE_AFTER_SECONDS:
            announced = True
            sink.still_running(plan, sorted(hub.names[worker] for worker in waiting))
        try:
            source, kind, payload = inbox.get(timeout=0.1)
        except queue.Empty:
            continue
        hub.route(source, kind, payload)
