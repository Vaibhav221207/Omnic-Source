"""Shared helpers for the test suite.

Tests use only the standard library. They start real Python and Node.js
workers, so both runtimes must be installed, but they never use the network.
"""

from __future__ import annotations

import atexit
import os
import subprocess
import sys
import tempfile
import textwrap
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from omnic.adapters import Registry, default_registry  # noqa: E402
from omnic.adapters.base import BlockError  # noqa: E402
from omnic.engine import execute  # noqa: E402
from omnic.output import Sink  # noqa: E402
from omnic.plan import Block, Plan, build_plan  # noqa: E402

_registry: Registry | None = None


def registry() -> Registry:
    """One registry for the whole test run, so the JavaScript checker starts once."""
    global _registry
    if _registry is None:
        _registry = default_registry()
        atexit.register(_registry.close)
    return _registry


def poly(text: str) -> str:
    """Write test programs indented inside test code."""
    return textwrap.dedent(text).lstrip("\n")


def plan_for(text: str, *, permissive: bool = False, classifier: Any = None,
             reg: Registry | None = None, file: str = "test.poly", predict: bool = True) -> Plan:
    return build_plan(poly(text), file, reg or registry(), permissive=permissive,
                      classifier=classifier, predict=predict)


@dataclass
class Recording(Sink):
    """A sink that remembers everything, for assertions."""

    outputs: list[tuple[str, str, str]] = field(default_factory=list)  # language, stream, text
    failures: list[tuple[str | None, BlockError]] = field(default_factory=list)
    blocks_started: list[int] = field(default_factory=list)
    not_runnable_plan: Plan | None = None
    background_count: int = 0
    still_running_languages: list[str] | None = None
    exit_code: int | None = None

    def not_runnable(self, plan: Plan) -> None:
        self.not_runnable_plan = plan

    def block_start(self, block: Block) -> None:
        self.blocks_started.append(block.index)

    def output(self, block: Block, stream: str, text: str) -> None:
        self.outputs.append((block.language, stream, text))

    def background(self, language: str | None, stream: str, text: str) -> None:
        self.outputs.append((language or "omnic", stream, text))
        self.background_count += 1

    def still_running(self, plan: Plan, languages: list[str]) -> None:
        self.still_running_languages = languages

    def failure(self, plan: Plan, block: Block | None, language: str | None, error: BlockError) -> None:
        self.failures.append((language, error))

    def end(self, exit_code: int) -> None:
        self.exit_code = exit_code

    @property
    def stdout(self) -> str:
        return "".join(text for _, stream, text in self.outputs if stream == "stdout")

    @property
    def stderr(self) -> str:
        return "".join(text for _, stream, text in self.outputs if stream == "stderr")

    @property
    def error(self) -> BlockError:
        assert self.failures, "expected the run to fail"
        return self.failures[0][1]


def run_text(text: str, *, permissive: bool = False, timeout: float = 30.0, predict: bool = True,
             reg: Registry | None = None, cancel: threading.Event | None = None,
             file: str | None = None) -> Recording:
    """Plan and run a program in this process, returning what happened."""
    reg = reg or registry()
    with tempfile.TemporaryDirectory() as folder:
        path = file or str(Path(folder) / "test.poly")
        Path(path).write_text(poly(text), encoding="utf-8")
        plan = build_plan(poly(text), path, reg, permissive=permissive, predict=predict)
        recording = Recording()
        execute(plan, reg, recording, timeout=timeout, cancel=cancel)
        return recording


def run_cli(*args: str, text: str | None = None, stdin: str | None = None,
            env: dict[str, str] | None = None, cwd: str | None = None,
            timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    """Run the real command line in a child process.

    When `text` is given it is written to a temporary .poly file whose path
    replaces the argument "FILE".
    """
    child_env = dict(os.environ)
    child_env["PYTHONPATH"] = str(SRC)
    child_env.pop("OMNIC_NODE", None)
    child_env.pop("OMNIC_PYTHON", None)
    child_env.update(env or {})
    with tempfile.TemporaryDirectory() as folder:
        arguments = list(args)
        if text is not None:
            path = Path(folder) / "test.poly"
            path.write_text(poly(text), encoding="utf-8")
            arguments = [str(path) if argument == "FILE" else argument for argument in arguments]
        return subprocess.run(
            [sys.executable, "-m", "omnic", *arguments],
            input=stdin, capture_output=True, text=True, encoding="utf-8",
            env=child_env, cwd=cwd or folder, timeout=timeout,
        )


def pid_alive(pid: int) -> bool:
    """Is a process with this id still running?"""
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x1000, False, pid)  # query limited information
        if not handle:
            return False
        code = ctypes.c_ulong()
        kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
        kernel32.CloseHandle(ctypes.c_void_p(handle))
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True
