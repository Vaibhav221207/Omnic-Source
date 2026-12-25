"""Build the release packages into dist/.

    python tools/build_release.py

Produces:
    dist/omnic-<version>-py3-none-any.whl     the command-line runner (wheel)
    dist/omnic-<version>.tar.gz               the same as a source archive
    dist/omnic-studio-<version>.vsix          the VS Code extension
    dist/SHA256SUMS.txt                       checksums of the three files

Needs Python, Node.js with npm, and internet access once: the Python build
tools (`build`, `setuptools`) and the extension's build tools (from
studio/package-lock.json) are downloaded. Omnic itself has no dependencies.

Nothing is published. This only writes files under dist/.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import tempfile
import venv
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
sys.path.insert(0, str(ROOT / "tools"))

import check_release  # noqa: E402


def run(command: list[str], cwd: Path) -> None:
    print(f"> {' '.join(str(part) for part in command)}")
    subprocess.run(command, cwd=cwd, check=True)


def build_python(version: str) -> list[Path]:
    with tempfile.TemporaryDirectory() as folder:
        print("Creating a temporary environment for the Python build tools...")
        venv.EnvBuilder(with_pip=True).create(folder)
        python = Path(folder) / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        run([str(python), "-m", "pip", "install", "--quiet", "build"], ROOT)
        run([str(python), "-m", "build", "--outdir", str(DIST)], ROOT)
    for leftover in (ROOT / "build", ROOT / "src" / "omnic.egg-info"):
        shutil.rmtree(leftover, ignore_errors=True)
    wheel = DIST / f"omnic-{version}-py3-none-any.whl"
    sdist = DIST / f"omnic-{version}.tar.gz"
    with zipfile.ZipFile(wheel) as archive:
        names = archive.namelist()
    for needed in (
        "omnic/cli.py",
        "omnic/adapters/workers/python_worker.py",
        "omnic/adapters/workers/javascript_worker.cjs",
        "omnic/adapters/workers/javascript_checker.cjs",
    ):
        if needed not in names:
            raise SystemExit(f"The wheel is missing {needed}.")
    if not any(name.endswith(".dist-info/licenses/LICENSE") for name in names):
        raise SystemExit("The wheel does not contain the LICENSE file.")
    if any(name.startswith(("tests/", "evaluation/")) for name in names):
        raise SystemExit("The wheel must not contain tests or evaluation files.")
    return [wheel, sdist]


def build_extension(version: str) -> Path:
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("npm was not found. Install Node.js to build the extension.")
    studio = ROOT / "studio"
    run([npm, "ci", "--no-audit", "--no-fund"], studio)
    run([npm, "test"], studio)
    run([npm, "run", "package"], studio)
    vsix = DIST / f"omnic-studio-{version}.vsix"
    if not vsix.exists():
        raise SystemExit(f"Expected {vsix} to be created.")
    with zipfile.ZipFile(vsix) as archive:
        names = archive.namelist()
    for needed in ("extension/out/extension.js", "extension/package.json",
                   "extension/syntaxes/poly.tmLanguage.json", "extension/media/setup.md",
                   "extension/LICENSE.txt",
                   # The bundled runner: the extension works without pip install.
                   "extension/runner/run_omnic.py", "extension/runner/omnic/cli.py",
                   "extension/runner/omnic/adapters/workers/javascript_worker.cjs",
                   "extension/runner/omnic/adapters/workers/javascript_checker.cjs",
                   "extension/runner/omnic/adapters/workers/python_worker.py",
                   "extension/runner/omnic/adapters/workers/verify_observer.mjs",
                   "extension/runner/omnic/verify/selftest/expected.json",
                   "extension/runner/omnic/verify/selftest/inputs.jsonl",
                   "extension/runner/omnic/verify/selftest/pair.py",
                   "extension/runner/omnic/verify/selftest/pair.mjs",
                   "extension/runner/omnic/verify/selftest/pair.ts"):
        if needed not in names:
            raise SystemExit(f"The extension package is missing {needed}.")
    unwanted = [name for name in names
                if "/src/" in name or "/node_modules/" in name or "/out/test/" in name
                or "__pycache__" in name or "/scripts/" in name]
    if unwanted:
        raise SystemExit(f"The extension package contains files it should not: {unwanted[:5]}")
    return vsix


def main() -> int:
    if check_release.main() != 0:
        print("Fix the problems above before building.")
        return 1
    version = next(iter(check_release.versions().values()))
    shutil.rmtree(DIST, ignore_errors=True)
    DIST.mkdir()
    files = [*build_python(version), build_extension(version)]
    lines = []
    for path in files:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.name}")
    (DIST / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\nBuilt:")
    for path in files:
        print(f"  dist/{path.name}  ({path.stat().st_size:,} bytes)")
    print("  dist/SHA256SUMS.txt")
    print("\nNothing was published. Next: python tools/clean_install_trial.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
