"""A worker that runs blocks in a separate, long-lived process.

The Python and JavaScript adapters use this class. It starts the runtime
once, sends each block as a JSON line, and reads replies (see protocol.py).
An adapter for a compiled language is free to implement `Worker` another way.

Messages from every process worker of a run arrive in one shared queue, the
"inbox" of the run's WorkerContext. That matters once programs keep running:
while one worker runs a block, another may print from a timer or a server.
The worker that is waiting handles its own messages and passes everything
else to `context.route`, which the engine provides.

Calls between languages are the exception: the thread reading a worker's pipe
offers them to `context.relay` first, because waiting for the main thread
costs time on every call.
"""

from __future__ import annotations

import codecs
import json
import math
import os
import queue
import secrets
import subprocess
import sys
import threading
import time
from typing import Any

from omnic import _winjob
from omnic.adapters.base import (
    BlockError,
    BlockRequest,
    BlockResult,
    OutputSink,
    Worker,
    WorkerContext,
)
from omnic.errors import ProtocolError, WorkerCrashed
from omnic.protocol import checked_changes, checked_store, decode_line, parse_error

STDERR_TAIL_BYTES = 64 * 1024
START_TIMEOUT_SECONDS = 20.0
EXIT_GRACE_SECONDS = 3.0


class ProcessWorker(Worker):
    def __init__(
        self,
        argv: list[str],
        *,
        language: str,
        context: WorkerContext,
        env: dict[str, str] | None = None,
        reads_while_writing: bool = False,
        name: str = "",
        link_role: str | None = None,
        private_input: bool = False,
    ) -> None:
        self.language = language
        self.name = name or language  # the adapter's name, as other runtimes use it
        # "listen" or "connect": this worker program's end of a direct channel.
        self.link_role = link_role
        self.listening = False  # set once the program says its channel is open
        # True only if the worker program keeps reading its input even while it
        # is stuck writing output. See `_Hub._may_write` in engine.py.
        self.reads_while_writing = reads_while_writing
        self._cancel = context.cancel
        self._inbox = context.inbox
        self._route = context.route
        self._relay = context.relay
        self._order = context.order
        self._sent_directly = context.sent_directly
        self._token = secrets.token_hex(16)
        self._stderr_tail = bytearray()
        self._send_lock = threading.Lock()
        self._next_id = 0
        self._closed = False
        self._late_error: BlockError | None = None

        child_env = dict(os.environ if env is None else env)
        child_env["OMNIC_WORKER_TOKEN"] = self._token
        flags = 0
        if sys.platform == "win32":
            # Own process group: Ctrl+C reaches only the coordinator, which
            # then stops the workers in an orderly way. No console window.
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        # On Windows a program that waits to read its standard input stops
        # every other look at that input until something arrives; loading
        # numpy, for one, then hangs. With `private_input` requests come on a
        # pipe of their own, named in OMNIC_INPUT_HANDLE, and standard input is empty.
        extra: dict[str, Any] = {}
        reader = None
        if private_input and sys.platform == "win32":
            import msvcrt

            reader, writer = os.pipe()
            handle = msvcrt.get_osfhandle(reader)
            os.set_handle_inheritable(handle, True)
            child_env["OMNIC_INPUT_HANDLE"] = str(handle)
            startup = subprocess.STARTUPINFO()
            startup.lpAttributeList = {"handle_list": [handle]}  # this child only
            extra = {"stdin": subprocess.DEVNULL, "startupinfo": startup}
        try:
            self._process = subprocess.Popen(
                argv,
                stdin=extra.pop("stdin", subprocess.PIPE),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=child_env,
                creationflags=flags,
                **extra,
            )
        except OSError as error:
            if reader is not None:
                os.close(reader)
                os.close(writer)
            raise WorkerCrashed(f"Could not start the {language} worker: {error}") from None
        if reader is not None:
            os.close(reader)  # the worker has its own copy
            self._input = os.fdopen(writer, "wb")
        else:
            self._input = self._process.stdin
        _winjob.protect(getattr(self._process, "_handle", 0))

        self._stdout_thread = threading.Thread(target=self._read_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._read_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()
        try:
            self._wait_until_ready()
        except BaseException:
            self.close()
            raise

    # ----- background readers -------------------------------------------------

    def _put(self, kind: str, payload: Any) -> None:
        self._inbox.put((self, kind, payload))

    def _arrived(self, kind: str, payload: Any) -> None:
        """Hand a message from the worker's output pipe to the engine, in order."""
        event = payload if kind == "event" else {}
        name = event.get("event")
        a_call = name in ("call", "returned")
        now = self._order.arrive(
            self.name, event.get("after", {}), lambda: self._put(kind, payload),
            output=name == "output", ended=kind == "eof", may_wait=a_call,
        )
        if now and not self._relayed(payload):
            self._put(kind, payload)

    def _read_stdout(self) -> None:
        token = self._token.encode("ascii")
        stream = self._process.stdout
        assert stream is not None
        try:
            for raw in stream:
                position = raw.find(token)
                if position < 0:
                    # Windows programs end lines with CR LF; keep output uniform.
                    self._arrived("stray", raw.decode("utf-8", "replace").replace("\r\n", "\n"))
                    continue
                if position > 0:
                    # Output written straight to the pipe without a newline,
                    # followed by a protocol line.
                    self._arrived("stray", raw[:position].decode("utf-8", "replace"))
                try:
                    event = decode_line(raw[position + len(token):].decode("utf-8"))
                except (UnicodeDecodeError, ProtocolError) as error:
                    self._arrived("invalid", str(error))
                    continue
                self._arrived("event", event)
        except (OSError, ValueError):
            pass
        self._arrived("eof", None)

    def _relayed(self, event: dict[str, Any]) -> bool:
        """Pass a call or its answer on at once, if the engine can from this thread."""
        if self._relay is None:
            return False
        try:
            return self._relay(self, event)
        except Exception:
            # This thread must survive. The main thread gets the message and
            # meets the same problem where it can be reported.
            return False

    def _read_stderr(self) -> None:
        stream = self._process.stderr
        assert stream is not None
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        try:
            while True:
                chunk = stream.read1(8192)
                if not chunk:
                    break
                self._stderr_tail += chunk
                if len(self._stderr_tail) > STDERR_TAIL_BYTES:
                    del self._stderr_tail[: len(self._stderr_tail) - STDERR_TAIL_BYTES]
                text = decoder.decode(chunk).replace("\r\n", "\n")
                if text:
                    self._put("stderr", text)
        except (OSError, ValueError):
            pass

    # ----- helpers ------------------------------------------------------------

    def crash_message(self) -> str:
        try:
            code = self._process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            code = None
        message = f"The {self.language} worker stopped unexpectedly"
        message += f" (exit code {code})." if code is not None else "."
        tail = bytes(self._stderr_tail).decode("utf-8", "replace").strip()
        if tail:
            message += "\nLast output from the worker:\n" + tail[-2000:]
        return message

    def send(self, message: dict[str, Any]) -> bool:
        """Send one request to the worker process. False if it is gone."""
        data = json.dumps(message, ensure_ascii=True, allow_nan=False).encode("ascii") + b"\n"
        with self._send_lock:
            try:
                assert self._input is not None
                self._input.write(data)
                self._input.flush()
                return True
            except (OSError, ValueError):
                return False

    def _pass_on(self, source: Any, kind: str, payload: Any) -> None:
        """Hand a message this wait is not about to the engine."""
        if self._route is not None:
            self._route(source, kind, payload)

    def _wait_until_ready(self) -> None:
        deadline = time.monotonic() + START_TIMEOUT_SECONDS
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise WorkerCrashed(
                    f"The {self.language} worker did not start within "
                    f"{START_TIMEOUT_SECONDS:.0f} seconds."
                )
            try:
                source, kind, payload = self._inbox.get(timeout=min(remaining, 0.1))
            except queue.Empty:
                continue
            if source is not self:
                self._pass_on(source, kind, payload)
            elif kind == "event" and payload["event"] == "ready":
                self.listening = self.link_role == "listen" and payload.get("link") is True
                return
            elif kind == "eof":
                raise WorkerCrashed(self.crash_message())
            elif kind == "invalid":
                raise ProtocolError(
                    f"The {self.language} worker sent an invalid reply while starting: {payload}"
                )

    def _kill(self) -> None:
        if self._process.poll() is None:
            try:
                self._process.kill()
            except OSError:
                pass

    def _say_goodbye(self) -> None:
        self.send({"op": "exit"})
        try:
            assert self._input is not None
            self._input.close()
        except (OSError, ValueError):
            pass

    # ----- Worker interface ---------------------------------------------------

    def run_block(self, request: BlockRequest, timeout: float, emit: OutputSink) -> BlockResult:
        if self._closed:
            return BlockResult(error=BlockError("crash", f"The {self.language} worker is closed."))
        self._next_id += 1
        block_id = self._next_id
        message = {
            "op": "run",
            "id": block_id,
            "code": request.code,
            "file": request.file,
            "line": request.line,
            "store": request.store,
        }
        if request.imports or request.exports:  # only the languages that share names
            message["imports"] = request.imports
            # exports is the complete list of crossing names, even for a
            # block that only calls a function and never reads them itself.
            message["exports"] = list(request.exports)
            message["versions"] = request.versions
            message["replaced"] = request.replaced
            message["in_place"] = list(request.in_place)
            message["same"] = [list(group) for group in request.same]
        wait = {sender: counts[self.name] for sender, counts in self._sent_directly.items()
                if self.name in counts}
        if wait:
            message["wait"] = wait
        sent = self.send(message)
        if not sent:
            return BlockResult(error=BlockError("crash", self.crash_message()))

        limited = timeout is not None and 0 < timeout < math.inf
        deadline = time.monotonic() + timeout if limited else math.inf
        while True:
            if self._cancel.is_set():
                self._kill()
                return BlockResult(error=BlockError("interrupted", "Stopped on request."))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self._kill()
                return BlockResult(
                    error=BlockError(
                        "timeout",
                        f"The block ran longer than the {timeout:g} second limit and was stopped. "
                        "If it is meant to keep running, such as a server, use --timeout 0.",
                    )
                )
            try:
                source, kind, payload = self._inbox.get(timeout=min(remaining, 0.1))
            except queue.Empty:
                continue
            if source is not self:
                self._pass_on(source, kind, payload)
                # An uncaught background error can be the failed call this
                # very block is waiting for. It may have no block time limit.
                if kind == "event" and payload["event"] == "fault":
                    self._kill()
                    return BlockResult(error=parse_error(payload["error"]))
            elif kind == "stderr":
                emit("stderr", payload)
            elif kind == "stray":
                emit("stdout", payload)
            elif kind == "eof":
                return BlockResult(error=BlockError("crash", self.crash_message()))
            elif kind == "invalid":
                self._kill()
                return BlockResult(
                    error=BlockError(
                        "protocol", f"The {self.language} worker sent an invalid reply: {payload}"
                    )
                )
            elif payload["event"] == "output":
                emit(payload["stream"], payload["text"])
            elif payload["event"] == "fault":
                return BlockResult(error=parse_error(payload["error"]))
            elif payload["event"] == "result":
                if payload["id"] != block_id:
                    self._kill()
                    return BlockResult(
                        error=BlockError(
                            "protocol",
                            f"The {self.language} worker answered block {payload['id']} "
                            f"while block {block_id} was running.",
                        )
                    )
                if "sent" in payload:
                    self._sent_directly[self.name] = payload["sent"]
                if not payload["ok"]:
                    return BlockResult(error=parse_error(payload["error"]))
                store = checked_store(payload)
                if isinstance(store, BlockError):
                    return BlockResult(error=store)
                return checked_changes(payload, store)
            else:
                # Not about this block (for example "drained").
                self._pass_on(source, kind, payload)

    def finish(self) -> bool:
        """Tell the worker no more blocks will come. It answers "drained" when idle."""
        return not self._closed and self.send({"op": "finish"})

    def close(self) -> BlockError | None:
        if self._closed:
            return self._late_error
        self._closed = True
        process = self._process
        if self._cancel.is_set():
            self._kill()  # the user asked to stop: do not wait for a busy block
        goodbye = threading.Thread(target=self._say_goodbye, daemon=True)
        if process.poll() is None:
            # Writing to a worker that has stopped reading can block for ever, so
            # another thread does it; killing the worker then releases it.
            goodbye.start()
            try:
                process.wait(timeout=EXIT_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                self._kill()
            goodbye.join(timeout=0.5)
        try:
            process.wait(timeout=EXIT_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            pass
        if self._input is not None and not goodbye.is_alive():
            try:
                self._input.close()
            except OSError:
                pass
        # A reader can stay blocked if a program the user's code started still
        # holds the pipe open. Such threads are daemons; they are left behind
        # rather than risking a hang, and their pipes are not closed here.
        for thread, stream in (
            (self._stdout_thread, process.stdout),
            (self._stderr_thread, process.stderr),
        ):
            thread.join(timeout=0.5)
            if not thread.is_alive() and stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        # A failure reported after the last block (for example an error in a
        # JavaScript timer) must not disappear silently. Messages from other
        # workers stay in the inbox for whoever reads it next.
        self._order.release(self.name)  # nothing may stay held back
        kept = []
        while True:
            try:
                item = self._inbox.get_nowait()
            except queue.Empty:
                break
            source, kind, payload = item
            if source is not self:
                kept.append(item)
            elif kind == "event" and payload["event"] == "fault" and self._late_error is None:
                self._late_error = parse_error(payload["error"])
        for item in kept:
            self._inbox.put(item)
        return self._late_error
