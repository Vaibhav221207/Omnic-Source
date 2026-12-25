"""Which observer program reads values for which file, for `omnic verify`.

The comparison core (omnic/verify) knows no language. It asks this module for
the command that starts an observer for a given file. Adding a language means
adding an observer program in workers/ and a line here.
"""

from __future__ import annotations

import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from omnic.errors import UsageError

WORKERS = Path(__file__).resolve().parent / "workers"


class RuntimeMissing(UsageError):
    """The runtime needed for one side is not installed."""


@dataclass(frozen=True)
class ObserverCommand:
    language: str  # for people: shown in reports
    argv: tuple[str, ...]
    env: tuple[tuple[str, str], ...] = ()


PYTHON_SUFFIXES = (".py",)
NODE_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts")


def observer_for(path: Path) -> ObserverCommand:
    suffix = path.suffix.lower()
    if suffix in PYTHON_SUFFIXES:
        return ObserverCommand(
            "Python",
            (sys.executable, "-X", "utf8", "-B", str(WORKERS / "verify_observer.py")),
            (("PYTHONHASHSEED", "0"), ("PYTHONIOENCODING", "utf-8")),
        )
    if suffix in NODE_SUFFIXES:
        node = shutil.which("node")
        if node is None:
            raise RuntimeMissing("Node.js is needed to run JavaScript and TypeScript, "
                                 "and `node` was not found on PATH.")
        language = "TypeScript" if "ts" in suffix else "JavaScript"
        return ObserverCommand(language, (node, "--no-warnings", str(WORKERS / "verify_observer.mjs")))
    raise UsageError(
        f"{path.name}: omnic verify reads Python ({', '.join(PYTHON_SUFFIXES)}) and "
        f"JavaScript/TypeScript ({', '.join(NODE_SUFFIXES)}) files")
