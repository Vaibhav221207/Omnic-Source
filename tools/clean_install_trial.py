"""Install the built packages somewhere clean and check that they work.

    python tools/clean_install_trial.py

"Clean" means:
* a brand-new virtual environment in a temporary folder, with only the wheel
  installed (no access to this repository's source: PYTHONPATH is cleared and
  commands run from another folder);
* the VS Code extension installed into a temporary extensions folder and
  profile, so your own VS Code is not changed.

It is still the same computer, with the same Python, Node.js, and VS Code.
A trial on a different machine is the stronger test and is described in
docs/RELEASING.md.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
sys.path.insert(0, str(ROOT / "tools"))

import check_release  # noqa: E402

results: list[tuple[bool, str]] = []


def record(ok: bool, what: str, detail: str = "") -> None:
    results.append((ok, what))
    print(f"  {'ok  ' if ok else 'FAIL'}  {what}" + (f"\n        {detail}" if detail and not ok else ""))


def clean_env() -> dict[str, str]:
    env = dict(os.environ)
    for name in ("PYTHONPATH", "OMNIC_PYTHON", "OMNIC_NODE", "VIRTUAL_ENV"):
        env.pop(name, None)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def trial_cli(version: str, work: Path) -> None:
    print("Command-line runner")
    wheel = DIST / f"omnic-{version}-py3-none-any.whl"
    if not wheel.exists():
        record(False, f"{wheel.name} exists in dist/")
        return
    environment = work / "venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    scripts = environment / ("Scripts" if sys.platform == "win32" else "bin")
    python = scripts / ("python.exe" if sys.platform == "win32" else "python")
    omnic = scripts / ("omnic.exe" if sys.platform == "win32" else "omnic")
    env = clean_env()
    install = subprocess.run(
        [str(python), "-m", "pip", "install", "--no-index", "--quiet", str(wheel)],
        capture_output=True, text=True, env=env, cwd=work,
    )
    record(install.returncode == 0, "the wheel installs offline with no dependencies", install.stderr)
    if install.returncode != 0:
        return

    programs = work / "programs"
    shutil.copytree(ROOT / "examples", programs)

    def omnic_run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(omnic), *args], capture_output=True, text=True,
                              encoding="utf-8", env=env, cwd=programs, timeout=120)

    reply = omnic_run("--version")
    record(reply.stdout.strip() == f"omnic {version}", f"`omnic --version` prints omnic {version}", reply.stdout + reply.stderr)

    where = subprocess.run([str(python), "-c", "import omnic; print(omnic.__file__)"],
                           capture_output=True, text=True, env=env, cwd=work)
    inside = str(environment).lower() in where.stdout.strip().lower()
    record(inside, "the installed package is used, not the repository source", where.stdout)

    reply = omnic_run("doctor", "--json")
    try:
        doctor = json.loads(reply.stdout)
        record(reply.returncode == 0 and doctor["ok"], "`omnic doctor` finds Python and Node.js", reply.stdout)
    except ValueError:
        record(False, "`omnic doctor --json` prints JSON", reply.stdout + reply.stderr)

    reply = omnic_run("run", "hello.poly")
    expected = ("[python] Python produced 10\n[javascript] JavaScript changed it to 30\n"
                "[python] Python reads 30 [1, 2, 30]\n")
    record(reply.returncode == 0 and reply.stdout == expected, "the header example runs", reply.stdout + reply.stderr)

    reply = omnic_run("run", "headerless.poly", "--offline")
    record(reply.returncode == 0 and "AREA IS 28.27" in reply.stdout, "the headerless example runs offline", reply.stdout + reply.stderr)

    if shutil.which("gcc") or os.environ.get("OMNIC_CC"):
        reply = omnic_run("run", "c-stats.poly")
        record(reply.returncode == 0 and "standard deviation 2.53" in reply.stdout,
               "the C example compiles and runs", reply.stdout + reply.stderr)
    else:
        print("  skip  gcc is not installed; the C example was not tried.")

    reply = omnic_run("run", "needs-a-tag.poly")
    record(reply.returncode == 3 and "could be Python or JavaScript" in reply.stderr and reply.stdout == "",
           "an ambiguous program is refused with an explanation", reply.stdout + reply.stderr)

    reply = omnic_run("run", "error-line.poly")
    record(reply.returncode == 1 and "error-line.poly:5:" in reply.stderr,
           "a runtime error names the original line", reply.stderr)

    reply = omnic_run("inspect", "hello.poly", "--json")
    try:
        report = json.loads(reply.stdout)
        record(report["schema"] == "omnic.inspect/1" and report["runnable"], "`omnic inspect --json` reports a runnable plan")
    except (ValueError, KeyError):
        record(False, "`omnic inspect --json` prints the report", reply.stdout + reply.stderr)

    reply = subprocess.run([str(python), "-m", "omnic", "--version"], capture_output=True, text=True, env=env, cwd=work)
    record(reply.stdout.strip() == f"omnic {version}", "`python -m omnic` works too", reply.stdout + reply.stderr)


def trial_extension(version: str, work: Path) -> None:
    print("VS Code extension")
    vsix = DIST / f"omnic-studio-{version}.vsix"
    if not vsix.exists():
        record(False, f"{vsix.name} exists in dist/")
        return
    code = shutil.which("code")
    if code is None:
        print("  skip  VS Code (`code`) is not on PATH; the extension install was not tried.")
        return
    common = [code, "--extensions-dir", str(work / "extensions"), "--user-data-dir", str(work / "profile")]
    install = subprocess.run([*common, "--install-extension", str(vsix)],
                             capture_output=True, text=True, timeout=300)
    record(install.returncode == 0, "the extension installs into a clean profile", install.stdout + install.stderr)
    listing = subprocess.run([*common, "--list-extensions", "--show-versions"],
                             capture_output=True, text=True, timeout=120)
    record(f"omnic-studio@{version}" in listing.stdout, f"VS Code lists omnic-studio@{version}", listing.stdout + listing.stderr)
    installed = list((work / "extensions").glob("*omnic-studio*"))
    has_code = bool(installed) and (installed[0] / "out" / "extension.js").exists()
    record(has_code, "the installed extension contains its compiled code")
    launcher = installed[0] / "runner" / "run_omnic.py" if installed else None
    record(bool(launcher) and launcher.exists(), "the installed extension contains the bundled runner")
    if not launcher or not launcher.exists():
        return
    # Start the bundled runner exactly as the extension does, with the plain
    # system Python, nothing pip-installed and PYTHONPATH cleared.
    env = clean_env()
    programs = work / "studio-programs"
    shutil.copytree(ROOT / "examples", programs)
    reply = subprocess.run([sys.executable, str(launcher), "--version"], capture_output=True,
                           text=True, env=env, cwd=programs)
    record(reply.stdout.strip() == f"omnic {version}", "the bundled runner reports the extension's version",
           reply.stdout + reply.stderr)
    reply = subprocess.run([sys.executable, str(launcher), "run", "headerless.poly"], capture_output=True,
                           text=True, encoding="utf-8", env=env, cwd=programs, timeout=120)
    record(reply.returncode == 0 and "AREA IS 28.27" in reply.stdout,
           "the bundled runner runs a headerless program without pip install", reply.stdout + reply.stderr)


def main() -> int:
    version = next(iter(check_release.versions().values()))
    work = Path(tempfile.mkdtemp(prefix="omnic-trial-"))
    print(f"Clean-install trial for version {version}\n")
    try:
        trial_cli(version, work)
        trial_extension(version, work)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    failed = [what for ok, what in results if not ok]
    print(f"\n{len(results) - len(failed)} checks passed, {len(failed)} failed.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
