"""Checks that must hold before a release is built.

    python tools/check_release.py

1. One version number everywhere: pyproject.toml, the Python package, the
   extension's package.json and package-lock.json, and both changelogs.
2. No machine-specific paths, personal details, or secrets in release files.

The unit tests call the same functions, so a mismatch also fails the test run.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SKIP_FOLDERS = {".git", "node_modules", "dist", "out", "__pycache__", ".venv", "build",
                ".vscode-test"}
SKIP_SUFFIXES = {".vsix", ".whl", ".gz", ".png", ".pyc", ".egg-info"}
SKIP_FILES = {"package-lock.json"}

# Each entry: (description, pattern). Patterns describe things that must not
# appear in a file that ships or is committed.
FORBIDDEN = [
    ("a Windows user folder", re.compile(r"[A-Za-z]:[\\/]+Users[\\/]", re.IGNORECASE)),
    ("a macOS or Linux home folder", re.compile(r"(?<![\w.])/(?:Users|home)/[A-Za-z]")),
    ("the development drive path", re.compile(r"[A-Za-z]:[\\/]+omnic", re.IGNORECASE)),
    ("an e-mail address", re.compile(r"[\w.+-]+@(?!example\.)[\w-]+\.(?:com|org|net|io|ai|dev)\b")),
    ("an API key", re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{20,}\b")),
    ("a key assignment", re.compile(r"(?:API_KEY|SECRET|TOKEN|PASSWORD)\s*=\s*[\"'][^\"'\s]{12,}[\"']")),
]


def versions() -> dict[str, str]:
    """Every place a version number is written, mapped to what it says."""
    found: dict[str, str] = {}
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    found["pyproject.toml"] = re.search(r'^version = "([^"]+)"', pyproject, re.MULTILINE).group(1)
    package = (ROOT / "src" / "omnic" / "__init__.py").read_text(encoding="utf-8")
    found["src/omnic/__init__.py"] = re.search(r'__version__ = "([^"]+)"', package).group(1)
    manifest = json.loads((ROOT / "studio" / "package.json").read_text(encoding="utf-8"))
    found["studio/package.json"] = manifest["version"]
    lock_path = ROOT / "studio" / "package-lock.json"
    if lock_path.exists():
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
        found["studio/package-lock.json"] = lock["version"]
    for name in ("CHANGELOG.md", "studio/CHANGELOG.md"):
        text = (ROOT / name).read_text(encoding="utf-8")
        found[name] = re.search(r"^## (\d+\.\d+\.\d+\S*)", text, re.MULTILINE).group(1)
    return found


def release_files() -> list[Path]:
    files = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(ROOT)
        if any(part in SKIP_FOLDERS or part.endswith(".egg-info") for part in relative.parts):
            continue
        if path.suffix in SKIP_SUFFIXES or path.name in SKIP_FILES:
            continue
        files.append(path)
    return files


def forbidden_content() -> list[str]:
    """Lines in release files that look machine-specific, personal, or secret."""
    this_file = Path(__file__).resolve()
    problems = []
    for path in release_files():
        if path.resolve() == this_file:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for number, line in enumerate(text.split("\n"), start=1):
            for description, pattern in FORBIDDEN:
                if pattern.search(line):
                    problems.append(f"{path.relative_to(ROOT)}:{number}: contains {description}")
    return problems


def main() -> int:
    found = versions()
    ok = True
    if len(set(found.values())) != 1:
        ok = False
        print("Version numbers differ:")
        for name, version in found.items():
            print(f"  {version:<10} {name}")
    else:
        print(f"Version {next(iter(found.values()))} in {len(found)} places.")
    problems = forbidden_content()
    if problems:
        ok = False
        print("Release files contain things that should not ship:")
        for problem in problems:
            print(f"  {problem}")
    else:
        print(f"No machine paths, personal details, or secrets found in {len(release_files())} files.")
    licence = ROOT / "LICENSE"
    extension_licence = ROOT / "studio" / "LICENSE"
    if not licence.exists() or not extension_licence.exists():
        ok = False
        print("A LICENSE file is missing from the project folder or from studio/.")
    elif licence.read_bytes() != extension_licence.read_bytes():
        ok = False
        print("LICENSE and studio/LICENSE differ; they must hold the same text.")
    else:
        print(f"Licence: {licence.read_text(encoding='utf-8').splitlines()[0]}.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
