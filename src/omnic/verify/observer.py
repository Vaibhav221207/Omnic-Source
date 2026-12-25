"""One running observer process, as the comparison core sees it.

An observer reads one JSON request per line and answers with lines that start
with MARK. Everything else it prints is the user's own output and is kept
aside. If a call runs too long, the process is ended and started again, and
the call is reported as incomplete: an observer can never be left half-way.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from omnic import _winjob
from omnic.errors import WorkerCrashed

MARK = "\x1eOMNIC "


class CallTimedOut(Exception):
    pass


class Observer:
    def __init__(self, argv: tuple[str, ...], env: tuple[tuple[str, str], ...], file: Path,
                 cwd: Path | None = None) -> None:
        self.argv = argv
        self.env = env
        self.file = file
        self.cwd = cwd
        self.functions: list[str] = []
        self.runtime: dict[str, Any] = {}
        self.output_lines = 0
        self._process: subprocess.Popen | None = None
        self._replies: queue.Queue = queue.Queue()
        self._stderr_tail = bytearray()

    # ----- life ---------------------------------------------------------------

    def start(self) -> None:
        env = dict(os.environ)
        env.update(self.env)
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        try:
            self._process = subprocess.Popen(
                list(self.argv), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, env=env, cwd=self.cwd, creationflags=flags)
        except OSError as error:
            raise WorkerCrashed(f"could not start the observer for {self.file.name}: {error}") from None
        _winjob.protect(getattr(self._process, "_handle", 0))
        self._replies = queue.Queue()
        threading.Thread(target=self._read_stdout, args=(self._process, self._replies),
                         daemon=True).start()
        threading.Thread(target=self._read_stderr, args=(self._process,), daemon=True).start()
        reply = self.request({"op": "load", "path": str(self.file)}, timeout=120)
        if "failure" in reply:
            self.close()
            raise WorkerCrashed(f"{self.file.name} could not be loaded: {reply['failure']}")
        self.functions = reply["functions"]
        self.runtime = reply.get("runtime", {})

    def restart(self) -> None:
        self.close()
        self.start()

    def close(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()

    # ----- requests -----------------------------------------------------------

    def request(self, message: dict, timeout: float) -> dict:
        process = self._process
        if process is None or process.poll() is not None:
            raise WorkerCrashed(self._crash_text())
        try:
            process.stdin.write((json.dumps(message, ensure_ascii=True) + "\n").encode("ascii"))
            process.stdin.flush()
        except OSError:
            raise WorkerCrashed(self._crash_text()) from None
        try:
            reply = self._replies.get(timeout=timeout if timeout > 0 else None)
        except queue.Empty:
            self.close()
            raise CallTimedOut(f"no answer within {timeout:g} s") from None
        if reply is None:
            raise WorkerCrashed(self._crash_text())
        return reply

    def _crash_text(self) -> str:
        tail = self._stderr_tail.decode("utf-8", "replace").strip()
        return f"the observer for {self.file.name} stopped" + (f": {tail[-1500:]}" if tail else "")

    def _read_stdout(self, process: subprocess.Popen, replies: queue.Queue) -> None:
        # `replies` belongs to this process only: after a restart, a late line
        # from the old process must not reach the new one's queue.
        with process.stdout:
            for raw in process.stdout:
                line = raw.decode("utf-8", "replace")
                at = line.find(MARK)
                if at < 0:
                    self.output_lines += 1
                    continue
                try:
                    replies.put(json.loads(line[at + len(MARK):]))
                except json.JSONDecodeError:
                    replies.put({"failure": "the observer sent an unreadable answer"})
        replies.put(None)

    def _read_stderr(self, process: subprocess.Popen) -> None:
        with process.stderr:
            for raw in process.stderr:
                self.output_lines += 1
                self._stderr_tail += raw
                del self._stderr_tail[:-4000]
