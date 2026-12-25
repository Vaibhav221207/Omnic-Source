"""Shortcuts for working on Omnic. Run from the project folder.

    python dev.py check           are Python and Node.js found?
    python dev.py demo            run examples/hello.poly
    python dev.py test            run the Python test suite
    python dev.py test-studio     run the VS Code extension's tests
    python dev.py test-vscode     run the extension inside your installed VS Code
    python dev.py eval            run the detection evaluation and print its report
    python dev.py semantics       run every Python/JavaScript difference case in both runtimes
    python dev.py bench           time sharing a value between Python and JavaScript (--quick for a short run)
    python dev.py bench-calls     row 3: calls against a hand-written pipe; fails above 1.6x (--quick)
    python dev.py run FILE ...    same as `omnic run FILE ...` using this source
    python dev.py inspect FILE    same as `omnic inspect FILE` using this source
    python dev.py release-check   versions agree; no machine paths or secrets
    python dev.py build           build the packages into dist/
    python dev.py trial           install the built packages somewhere clean and try them

Nothing here needs a virtual environment: Omnic has no Python dependencies.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def python(*args: str, cwd: Path = ROOT) -> int:
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    return subprocess.run([sys.executable, *args], cwd=cwd, env=env).returncode


def npm(*args: str) -> int:
    program = shutil.which("npm")
    if program is None:
        print("npm was not found. Install Node.js from https://nodejs.org first.")
        return 1
    studio = ROOT / "studio"
    if not (studio / "node_modules").exists():
        print("Installing the extension's build tools (first time only)...")
        if subprocess.run([program, "ci", "--no-audit", "--no-fund"], cwd=studio).returncode != 0:
            return 1
    return subprocess.run([program, *args], cwd=studio).returncode


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    command, rest = argv[0], argv[1:]
    if command == "check":
        return python("-m", "omnic", "doctor")
    if command == "demo":
        return python("-m", "omnic", "run", "examples/hello.poly")
    if command == "test":
        return python("-m", "unittest", "discover", "-s", "tests", "-t", ".", *rest)
    if command == "test-studio":
        return npm("test")
    if command == "test-vscode":
        return npm("run", "test:vscode")
    if command == "eval":
        return python("evaluation/run_eval.py", *rest)
    if command == "semantics":
        return python("evaluation/semantics/run_probes.py", *rest)
    if command == "bench":
        return python("tools/bench_sharing.py", *rest)
    if command == "bench-calls":
        return python("tools/bench_calls.py", *rest)
    if command in ("run", "inspect", "doctor"):
        return python("-m", "omnic", command, *rest, cwd=Path.cwd())
    if command == "release-check":
        return python("tools/check_release.py")
    if command == "build":
        return python("tools/build_release.py")
    if command == "trial":
        return python("tools/clean_install_trial.py")
    print(f"Unknown command {command!r}.\n{__doc__}")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
