"""JavaScript (Node.js) language adapter.

Syntax checks and name analysis are done by a small helper program written in
JavaScript (workers/javascript_checker.cjs), because only Node can say for
sure what is valid JavaScript. The helper parses text; it never runs it.
Blocks run in a separate, long-lived Node process (workers/javascript_worker.cjs).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

from omnic.adapters.base import (
    Analysis,
    Evidence,
    LanguageAdapter,
    RuntimeStatus,
    SyntaxCheck,
    Worker,
    WorkerContext,
)
from omnic.errors import WorkerCrashed
from omnic.procworker import ProcessWorker

MINIMUM_MAJOR = 20
WORKERS = Path(__file__).parent / "workers"
CHECKER_PATH = WORKERS / "javascript_checker.cjs"
WORKER_PATH = WORKERS / "javascript_worker.cjs"
INSTALL_HINT = (
    "Install Node.js 20 or newer from https://nodejs.org, then open a new terminal. "
    "If Node is installed somewhere unusual, set OMNIC_NODE to the full path of node.exe."
)


def _no_window_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


class JavaScriptAdapter(LanguageAdapter):
    name = "javascript"
    aliases = ("js", "node")
    display_name = "JavaScript"
    tag_marker = "//"
    requirements = (
        "Node.js 20 or newer on PATH (or OMNIC_NODE set to the path of node.exe). "
        "Blocks are synchronous scripts: use require(), not import or top-level await."
    )
    persistent_state = True
    needs_build = False
    callable = True
    shares_names = True

    def __init__(self) -> None:
        self._runtime: RuntimeStatus | None = None
        self._checker: subprocess.Popen[bytes] | None = None
        self._globals: frozenset[str] = frozenset()
        self._lock = threading.Lock()

    # ----- runtime ---------------------------------------------------------------

    def find_runtime(self) -> RuntimeStatus:
        if self._runtime is None:
            self._runtime = self._find_runtime()
        return self._runtime

    def _find_runtime(self) -> RuntimeStatus:
        override = os.environ.get("OMNIC_NODE", "").strip()
        executable = override or shutil.which("node")
        if not executable:
            return RuntimeStatus(False, problem="Node.js was not found on PATH.", hint=INSTALL_HINT)
        try:
            completed = subprocess.run(
                [executable, "--version"], capture_output=True, text=True, timeout=15,
                creationflags=_no_window_flags(),
            )
            match = re.match(r"v(\d+)\.(\d+)\.(\d+)", completed.stdout.strip())
        except (OSError, subprocess.TimeoutExpired):
            match = None
        if not match:
            return RuntimeStatus(
                False, executable=executable,
                problem=f"{executable!r} could not be run as Node.js.", hint=INSTALL_HINT,
            )
        version = ".".join(match.groups())
        if int(match.group(1)) < MINIMUM_MAJOR:
            return RuntimeStatus(
                False, executable=executable, version=version,
                problem=f"Node.js {version} is too old; Omnic needs version {MINIMUM_MAJOR} or newer.",
                hint=INSTALL_HINT,
            )
        return RuntimeStatus(True, executable=executable, version=version)

    # ----- analysis --------------------------------------------------------------

    def _start_checker(self) -> subprocess.Popen[bytes]:
        runtime = self.find_runtime()
        if not runtime.available or runtime.executable is None:
            raise WorkerCrashed(runtime.problem or "Node.js is not available.")
        try:
            checker = subprocess.Popen(
                [runtime.executable, str(CHECKER_PATH)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=_no_window_flags(),
            )
        except OSError as error:
            raise WorkerCrashed(f"Could not start the JavaScript syntax checker: {error}") from None
        ready = self._read_reply(checker)
        self._globals = frozenset(ready.get("globals", []))
        return checker

    @staticmethod
    def _read_reply(checker: subprocess.Popen[bytes]) -> dict[str, Any]:
        assert checker.stdout is not None
        line = checker.stdout.readline()
        if not line:
            raise WorkerCrashed("The JavaScript syntax checker stopped unexpectedly.")
        return json.loads(line.decode("utf-8"))

    def _ask(self, code: str) -> dict[str, Any]:
        with self._lock:
            if self._checker is None or self._checker.poll() is not None:
                self._checker = self._start_checker()
            checker = self._checker
            assert checker.stdin is not None
            try:
                checker.stdin.write(json.dumps({"id": 0, "code": code}).encode("ascii") + b"\n")
                checker.stdin.flush()
            except OSError:
                raise WorkerCrashed("The JavaScript syntax checker stopped unexpectedly.") from None
            return self._read_reply(checker)

    def builtin_names(self) -> frozenset[str]:
        if not self._globals:
            with self._lock:
                if self._checker is None or self._checker.poll() is not None:
                    self._checker = self._start_checker()
        return self._globals

    def analyze(self, code: str) -> Analysis:
        reply = self._ask(code)
        if not reply["ok"]:
            return Analysis(SyntaxCheck(
                ok=False,
                incomplete=bool(reply["incomplete"]),
                message=reply["message"],
                line=reply["line"] or 1,
            ))
        return Analysis(
            syntax=SyntaxCheck(ok=True),
            reads=frozenset(reply["reads"]),
            writes=frozenset(reply["writes"]),
            local_writes=frozenset(reply.get("local_writes", [])),
            deferred_reads=frozenset(reply.get("deferred_reads", [])),
            dynamic_scope=bool(reply["dynamic"]),
            evidence=tuple(Evidence(item["strength"], item["reason"]) for item in reply["evidence"]),
            notes=tuple(reply["notes"]),
            warnings=tuple(reply.get("warnings", [])),
            empty=bool(reply.get("empty", False)),
            failures=tuple(reply.get("failures", [])),
            effect=reply.get("effect"),
        )

    def close(self) -> None:
        with self._lock:
            checker, self._checker = self._checker, None
        if checker is None:
            return
        try:
            assert checker.stdin is not None
            checker.stdin.close()
            checker.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            checker.kill()
            checker.wait(timeout=3)
        if checker.stdout is not None:
            checker.stdout.close()

    # ----- execution -------------------------------------------------------------

    def start_worker(self, context: WorkerContext) -> Worker:
        runtime = self.find_runtime()
        assert runtime.executable is not None
        env = dict(os.environ, OMNIC_PEERS=",".join(p for p in context.peers if p != self.name))
        return ProcessWorker(
            [runtime.executable, str(WORKER_PATH)], language=self.display_name, context=context,
            env=env, name=self.name, link_role="connect",
        )
