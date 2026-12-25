# Building and releasing

"Release-ready" here means the packages are built, checked, and documented.
**Nothing in this document publishes anything.** Publishing to a package index,
a marketplace, or a code host is a separate step that needs the owner's
explicit decision.

## What a release contains

| File | What it is |
| --- | --- |
| `dist/omnic-<version>-py3-none-any.whl` | The command-line runner. |
| `dist/omnic-<version>.tar.gz` | The runner as a source archive. |
| `dist/omnic-studio-<version>.vsix` | The VS Code extension. |
| `dist/SHA256SUMS.txt` | Checksums of the three files. |

The runner and the extension always share one version number.

## Before building

Decisions only the owner can make. A release should not go out without them:

1. **Copyright holder.** The public source repository carries the existing MIT
   copyright attribution in [LICENSE](../LICENSE). Both the root and extension
   license files must agree.
2. **Publisher.** `studio/package.json` uses the placeholder publisher
   `omnic-local`. A marketplace needs a real publisher ID. Changing it changes
   the extension's identifier. The source preview does not publish to a marketplace.
3. **Repository address.** The source repository is
   [github.com/Vaibhav221207/Omnic](https://github.com/Vaibhav221207/Omnic-Source).
   Package metadata points to this repository; publishing packages remains a
   separate decision.

## Build

Requirements: Python 3.10+, Node.js 20+ with npm, and internet access once to
download build tools. Omnic itself has no dependencies.

```powershell
python dev.py test            # Python tests
python dev.py test-studio     # extension tests
python dev.py release-check   # one version everywhere; nothing personal in files
python dev.py build           # writes dist/
```

`build` runs the release check and the extension tests itself and stops if
either fails. It builds the Python packages in a temporary virtual environment
and installs the extension's build tools from `studio/package-lock.json` with
`npm ci`, so the same lock file gives the same tools each time.

## Try the packages

```powershell
python dev.py trial
```

This creates a new virtual environment in a temporary folder, installs only
the wheel (offline, since there are no dependencies), and runs the command from
outside this repository with `PYTHONPATH` cleared. It checks the version, the
runtime check, the examples, a refused ambiguous program, an error with its
original line, and the JSON report. If VS Code is on PATH it installs the
extension into a temporary profile and extensions folder and checks that VS
Code lists it. Your own VS Code settings and extensions are not touched.

```powershell
python dev.py test-vscode
```

This runs the extension inside your installed VS Code with a temporary profile
and checks activation, inspection, problems, hover, quick fixes, running, and
error marking. A VS Code window opens for a few seconds.

### A trial on another machine

The trial above uses the same computer, so it cannot catch something that only
this machine has. Before a public release, repeat it by hand on a Windows
machine that has never had Omnic on it:

1. Install Python 3.10+ and Node.js 20+.
2. `python -m pip install omnic-<version>-py3-none-any.whl`
3. `omnic doctor`
4. Follow [QUICKSTART.md](QUICKSTART.md) from step 3.
5. In VS Code: Extensions view, **…**, **Install from VSIX…**; open a `.poly`
   file; run **Omnic: Check Runtimes**; press `Ctrl+Alt+R`.

## Changing the version

Change it in all of these, then run `python dev.py release-check`:

- `pyproject.toml`
- `src/omnic/__init__.py`
- `studio/package.json` (then run `npm install --package-lock-only` in
  `studio/` to update the lock file)
- a new top entry in `CHANGELOG.md` and `studio/CHANGELOG.md`

If a JSON field was removed or changed meaning, also raise `INTERFACE_VERSION`
in `src/omnic/__init__.py` and `SUPPORTED_INTERFACE` in `studio/src/model.ts`,
and say so in both changelogs.

## Continuous integration

`.github/workflows/ci.yml` runs the Python tests, the extension tests, the
evaluation report, and a package build with the clean-install trial, on Windows
with several Python and Node.js versions.

The workflow is configured for the source repository; check its actual GitHub
Actions result before claiming a configuration is verified. Local results are
recorded in the changelog.

## Supported environments

| | Verified by running | Configured in CI, not yet run |
| --- | --- | --- |
| Windows 11 | yes | `windows-latest` |
| Python | 3.14 | 3.10, 3.12, 3.14 |
| Node.js | 24 | 20, 22, 24 |
| gcc (MinGW-w64) | 15.2 | the runner image's gcc |
| VS Code | 1.144 | |

Other operating systems are not supported in this release. Most of the code is
portable, and parts are Windows-specific on purpose (process groups, the job
object that ends workers when Omnic is killed).
