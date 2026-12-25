"""C language adapter (compiled with gcc).

C works differently from the Python and JavaScript adapters, which is why it
is a useful test of the adapter interface:

* **Header only.** C statements are found only under a `[c]` header. C is
  never a candidate for unlabelled lines, and `c` is not an inline tag, so a
  Python line such as `x = 7 // c` is never mistaken for a tag.
* **Compiled, one program per block.** Each C block becomes the body of
  `main()` in its own program. `#include` lines are moved to the top.
  Variables do not carry over to the next C block; pass values through the
  `shared_*` functions from omnic_shared.h.
* **Checked before running.** `analyze` asks gcc to check the block
  (`-fsyntax-only`), so C errors stop a run before any block starts, like
  syntax errors in the other languages. Checking compiles nothing and runs
  nothing.
* **Build files** (source, program, result) go to the run's scratch directory,
  which Omnic deletes when the run ends.

Shared data travels as JSON: on the program's standard input, and back through
a result file named by OMNIC_SHARED_OUT.
"""

from __future__ import annotations

import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from omnic import _winjob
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
from omnic.errors import SharedValueError
from omnic.shared import validate_store

RUNTIME_DIR = Path(__file__).parent / "workers"  # holds omnic_shared.h
CHECK_NAME = "omnic-check"
# -g keeps line information in the program, so a crash can be traced to its line.
COMPILE_FLAGS = ["-std=gnu17", "-O0", "-g", "-fdiagnostics-color=never"]
INSTALL_HINT = (
    "Install gcc (on Windows, for example MinGW-w64 from https://www.mingw-w64.org) and make sure "
    "`gcc --version` works in a new terminal, or set OMNIC_CC to the full path of gcc.exe. "
    "C is only needed for [c] blocks."
)
# gcc prints "path:line:column: error: message". The path may contain ':' on
# Windows, so the line and column are matched from the right.
DIAGNOSTIC = re.compile(r"^(?P<file>.*?):(?P<line>\d+):(?:(?P<column>\d+):)? (?:fatal )?error: (?P<message>.*)$")
# Windows reports crashes as large exit codes.
CRASHES = {
    0xC0000005: "an access violation (a bad pointer)",
    0xC0000094: "a division by zero",
    0xC00000FD: "a stack overflow",
    0xC0000409: "a buffer overrun was detected",
    0xC000001D: "an illegal instruction",
}


def _no_window_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def _c_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_source(code: str, file: str, first_line: int) -> str:
    """Wrap a C block as a whole program whose errors point at original lines.

    `#line` tells gcc which file and line each part came from, so its messages
    and `__LINE__` (used by the shared_* functions) name lines in the .poly file.
    """
    name = _c_string(file)
    includes: list[str] = []
    body: list[str] = []
    for offset, line in enumerate(code.split("\n")):
        if line.lstrip().startswith("#include"):
            includes.append(f"#line {first_line + offset} {name}")
            includes.append(line)
            body.append("")  # keep the line count so later lines keep their numbers
        else:
            body.append(line)
    return "\n".join([
        "#define __USE_MINGW_ANSI_STDIO 1",
        '#include "omnic_shared.h"',
        *includes,
        "int main(void) {",
        "omnic_begin();",
        f"#line {first_line} {name}",
        *body,
        ";",
        "return 0;",
        "}",
        "",
    ])


def first_error(output: str) -> tuple[str, int | None, int | None] | None:
    """The first error gcc reported: (message, line, column)."""
    for line in output.splitlines():
        match = DIAGNOSTIC.match(line.strip())
        if match:
            column = match.group("column")
            return match.group("message"), int(match.group("line")), int(column) if column else None
    return None


def first_message(output: str) -> str:
    for line in output.splitlines():
        if "error" in line or "undefined reference" in line:
            return line.strip()
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[-1] if lines else "the compiler gave no message"


def _image_layout(program: Path) -> tuple[int, int] | None:
    """The preferred load address and size of a 64-bit Windows program."""
    try:
        data = program.read_bytes()[:4096]
        header = struct.unpack_from("<I", data, 0x3C)[0]
        if data[header : header + 4] != b"PE\0\0":
            return None
        optional = header + 24
        if struct.unpack_from("<H", data, optional)[0] != 0x20B:  # PE32+ (64-bit)
            return None
        image_base = struct.unpack_from("<Q", data, optional + 24)[0]
        image_size = struct.unpack_from("<I", data, optional + 56)[0]
        return image_base, image_size
    except (OSError, struct.error):
        return None


def crash_location(addr2line: str | None, program: Path, offset: int, poly_file: str) -> tuple[int, str] | None:
    """Turn a crash address into (line in the .poly file, function name).

    The program records where in itself the crash happened. addr2line, which
    comes with gcc, reads the line information that -g stored. Returns None
    when the crash was outside the block's own code (for example inside a C
    library function) or the tools are missing.
    """
    layout = _image_layout(program)
    if addr2line is None or layout is None:
        return None
    image_base, image_size = layout
    if not 0 <= offset < image_size:
        return None
    try:
        completed = subprocess.run(
            [addr2line, "-f", "-e", str(program), hex(image_base + offset)],
            capture_output=True, text=True, timeout=20, creationflags=_no_window_flags(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    lines = completed.stdout.splitlines()
    if len(lines) < 2:
        return None
    function = lines[0].strip()
    where = lines[1].strip().split(" (discriminator")[0]
    file, _, number = where.rpartition(":")
    if not number.isdigit() or int(number) == 0:
        return None
    # A crash inside omnic_shared.h is reported at the block, not in the header.
    if Path(file.replace("\\", "/")).name.lower() != Path(poly_file).name.lower():
        return None
    return int(number), function


class CWorker(Worker):
    """Compiles and runs each C block as a separate program."""

    def __init__(self, compiler: str, context: WorkerContext) -> None:
        self.compiler = compiler
        self.context = context
        beside = Path(compiler).with_name("addr2line.exe" if sys.platform == "win32" else "addr2line")
        self.addr2line = str(beside) if beside.exists() else shutil.which("addr2line")
        self.count = 0
        self.process: subprocess.Popen[bytes] | None = None

    def _wait(self, process: subprocess.Popen[bytes], deadline: float) -> str | None:
        """Wait for a process; return "timeout" or "interrupted" if it had to be stopped."""
        while process.poll() is None:
            if self.context.cancel.is_set():
                process.kill()
                process.wait()
                return "interrupted"
            if time.monotonic() >= deadline:
                process.kill()
                process.wait()
                return "timeout"
            time.sleep(0.02)
        return None

    @staticmethod
    def _stopped(reason: str, timeout: float, line: int) -> BlockResult:
        if reason == "timeout":
            return BlockResult(error=BlockError(
                "timeout",
                f"The block ran longer than the {timeout:g} second limit and was stopped. "
                "For C this includes compiling.",
                line=line,
            ))
        return BlockResult(error=BlockError("interrupted", "Stopped on request.", line=line))

    def run_block(self, request: BlockRequest, timeout: float, emit: OutputSink) -> BlockResult:
        deadline = time.monotonic() + timeout
        self.count += 1
        folder = self.context.scratch_dir
        source = folder / f"c_block_{self.count}.c"
        program = folder / f"c_block_{self.count}{'.exe' if sys.platform == 'win32' else ''}"
        result_file = folder / f"c_block_{self.count}.json"
        source.write_text(build_source(request.code, request.file, request.line), encoding="utf-8")

        # 1. Compile.
        compile_process = subprocess.Popen(
            [self.compiler, *COMPILE_FLAGS, "-I", str(RUNTIME_DIR), str(source), "-o", str(program), "-lm"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, creationflags=_no_window_flags(),
        )
        _winjob.protect(getattr(compile_process, "_handle", 0))
        collected: list[bytes] = []
        reader = threading.Thread(target=lambda: collected.append(compile_process.stdout.read()), daemon=True)  # type: ignore[union-attr]
        reader.start()
        stopped = self._wait(compile_process, deadline)
        reader.join(timeout=5)
        if compile_process.stdout is not None:
            compile_process.stdout.close()
        if stopped:
            return self._stopped(stopped, timeout, request.line)
        if compile_process.returncode != 0:
            output = b"".join(collected).decode("utf-8", "replace")
            found = first_error(output)
            if found:
                message, line, column = found
                return BlockResult(error=BlockError("runtime", f"C compile error: {message}", line=line, column=column))
            return BlockResult(error=BlockError(
                "runtime", f"C build failed: {first_message(output)}", line=request.line,
            ))

        # 2. Run, with the shared data on standard input.
        env = dict(os.environ, OMNIC_SHARED_OUT=str(result_file))
        flags = _no_window_flags()
        if sys.platform == "win32":
            flags |= subprocess.CREATE_NEW_PROCESS_GROUP
        process = subprocess.Popen(
            [str(program)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=env, creationflags=flags,
        )
        self.process = process
        _winjob.protect(getattr(process, "_handle", 0))
        messages: queue.Queue[tuple[str, str]] = queue.Queue()

        def pump(stream, name: str) -> None:
            import codecs

            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            try:
                while True:
                    chunk = stream.read1(8192)
                    if not chunk:
                        break
                    text = decoder.decode(chunk).replace("\r\n", "\n")
                    if text:
                        messages.put((name, text))
            except (OSError, ValueError):
                pass

        readers = [
            threading.Thread(target=pump, args=(process.stdout, "stdout"), daemon=True),
            threading.Thread(target=pump, args=(process.stderr, "stderr"), daemon=True),
        ]
        for thread in readers:
            thread.start()
        try:
            assert process.stdin is not None
            process.stdin.write(json.dumps(request.store, ensure_ascii=True).encode("ascii"))
            process.stdin.close()
        except OSError:
            pass  # the program ended without reading its input; its exit says why

        stopped = None
        while process.poll() is None:
            try:
                stream, text = messages.get(timeout=0.05)
                emit(stream, text)
                continue
            except queue.Empty:
                pass
            if self.context.cancel.is_set():
                stopped = "interrupted"
            elif time.monotonic() >= deadline:
                stopped = "timeout"
            if stopped:
                process.kill()
                process.wait()
        # The program has ended. Collect the rest of its output; give up after
        # a moment if a program it started still holds the pipes open.
        for thread in readers:
            thread.join(timeout=2)
        while not messages.empty():
            stream, text = messages.get_nowait()
            emit(stream, text)
        for stream in (process.stdout, process.stderr):
            if stream is not None:
                stream.close()
        self.process = None
        if stopped:
            return self._stopped(stopped, timeout, request.line)

        # 3. Read the result.
        reply = None
        if result_file.exists():
            try:
                reply = json.loads(result_file.read_text(encoding="utf-8"))
            except (ValueError, UnicodeDecodeError):
                reply = None
        if isinstance(reply, dict) and isinstance(reply.get("error"), dict):
            error = reply["error"]
            kind = "shared" if error.get("kind") == "shared" else "runtime"
            line = error.get("line") if isinstance(error.get("line"), int) and error["line"] > 0 else request.line
            return BlockResult(error=BlockError(kind, str(error.get("message", "C runtime error")), line=line))
        code = process.returncode
        if code != 0:
            unsigned = code & 0xFFFFFFFF
            if unsigned in CRASHES:
                crash = reply.get("crash") if isinstance(reply, dict) else None
                found = None
                if isinstance(crash, dict) and isinstance(crash.get("offset"), int):
                    found = crash_location(self.addr2line, program, crash["offset"], request.file)
                if found is None:
                    return BlockResult(error=BlockError(
                        "runtime",
                        f"The C program crashed: {CRASHES[unsigned]}. The exact line is not known: "
                        "it happened inside a library function or the C runtime.",
                        line=request.line,
                    ))
                line, function = found
                inside = f" in the function {function}()" if function not in ("main", "??", "") else ""
                return BlockResult(error=BlockError(
                    "runtime", f"The C program crashed: {CRASHES[unsigned]}{inside}.", line=line,
                ))
            return BlockResult(error=BlockError(
                "exit", f"The C block exited with status {code}. Omnic stops the program here.",
                line=request.line,
            ))
        if not isinstance(reply, dict) or not isinstance(reply.get("store"), dict):
            return BlockResult(error=BlockError(
                "crash", "The C program ended without returning its shared data.", line=request.line,
            ))
        try:
            return BlockResult(store=validate_store(reply["store"]))
        except SharedValueError as problem:
            return BlockResult(error=BlockError("shared", str(problem), line=request.line))

    def close(self) -> BlockError | None:
        process, self.process = self.process, None
        if process is not None and process.poll() is None:
            process.kill()
            process.wait()
        return None


class CAdapter(LanguageAdapter):
    name = "c"
    aliases = ()
    display_name = "C"
    tag_marker = "//"
    requirements = (
        "gcc on PATH (for example MinGW-w64 on Windows), or OMNIC_CC set to the path of gcc. "
        "Only needed for [c] blocks. Each C block is compiled as the body of main()."
    )
    persistent_state = False
    needs_build = True
    detectable = False

    def __init__(self) -> None:
        self._runtime: RuntimeStatus | None = None

    def find_runtime(self) -> RuntimeStatus:
        if self._runtime is None:
            self._runtime = self._find_runtime()
        return self._runtime

    def _find_runtime(self) -> RuntimeStatus:
        override = os.environ.get("OMNIC_CC", "").strip()
        compiler = override or shutil.which("gcc")
        if not compiler:
            return RuntimeStatus(False, problem="gcc was not found on PATH.", hint=INSTALL_HINT)
        try:
            completed = subprocess.run(
                [compiler, "-dumpfullversion", "-dumpversion"], capture_output=True, text=True,
                timeout=20, creationflags=_no_window_flags(),
            )
            version = completed.stdout.strip().splitlines()[0] if completed.stdout.strip() else ""
        except (OSError, subprocess.TimeoutExpired, IndexError):
            version = ""
        if not re.match(r"^\d+(\.\d+)*$", version):
            return RuntimeStatus(
                False, executable=compiler,
                problem=f"{compiler!r} could not be run as gcc.", hint=INSTALL_HINT,
            )
        return RuntimeStatus(True, executable=compiler, version=version)

    def analyze(self, code: str) -> Analysis:
        """Ask gcc to check the block without building or running anything."""
        runtime = self.find_runtime()
        if not runtime.available or runtime.executable is None:
            return Analysis(SyntaxCheck(ok=False, message=runtime.problem or "gcc is not available", line=1))
        with tempfile.TemporaryDirectory(prefix="omnic-c-check-") as folder:
            source = Path(folder) / "check.c"
            source.write_text(build_source(code, CHECK_NAME, 1), encoding="utf-8")
            try:
                completed = subprocess.run(
                    [runtime.executable, *COMPILE_FLAGS, "-fsyntax-only", "-I", str(RUNTIME_DIR), str(source)],
                    capture_output=True, timeout=60, creationflags=_no_window_flags(),
                )
            except subprocess.TimeoutExpired:
                return Analysis(SyntaxCheck(ok=False, message="gcc did not finish checking within 60 seconds", line=1))
        if completed.returncode == 0:
            return Analysis(SyntaxCheck(ok=True))
        output = completed.stderr.decode("utf-8", "replace")
        found = first_error(output)
        if found is None:
            return Analysis(SyntaxCheck(ok=False, message=first_message(output), line=1))
        message, line, column = found
        line_count = code.count("\n") + 1
        return Analysis(SyntaxCheck(
            ok=False, message=message, line=min(max(line or 1, 1), line_count), column=column,
        ))

    def start_worker(self, context: WorkerContext) -> Worker:
        runtime = self.find_runtime()
        assert runtime.executable is not None
        return CWorker(runtime.executable, context)
