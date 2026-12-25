# Quickstart

This takes about ten minutes on Windows. Install Omnic from source, run a
mixed-language program, and try the Python/JavaScript/TypeScript verifier. No
prebuilt installer or account is required.

## 1. Check what you have

Open PowerShell and run:

```powershell
git --version
python --version
node --version
```

Install [Git](https://git-scm.com/download/win), [Python](https://www.python.org/downloads/)
3.10 or newer, and [Node.js](https://nodejs.org) if you need them. Node.js 20+
is enough for JavaScript blocks and JavaScript-only verification. Use Node.js
**24.x** for native TypeScript and the full verifier self-test (current Node.js
22 releases with native type stripping also work). Open a fresh PowerShell window after installing any
runtime so its PATH changes take effect.

gcc is optional; it is needed only for `[c]` blocks. Without it, C is listed
as missing by `doctor`; Python and JavaScript examples still work.

## 2. Clone and install from source

In PowerShell, run these from the folder where you want the checkout:

```powershell
git clone https://github.com/Vaibhav221207/Omnic-Source.git
Set-Location Omnic-Source
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install .
& .\.venv\Scripts\python.exe -m omnic doctor
```

If you already have the checkout, start at `Set-Location`. The first pip
installation may download standard build tools; Omnic itself has no additional
runtime dependencies and needs no API key. Keep running the commands below
from the checkout's root. The explicit virtual-environment interpreter avoids
needing to activate a PowerShell script or add the command to PATH. If you
activate that same environment, the shorter `omnic doctor` and `omnic run ...`
commands work too.

`doctor` should show Omnic 0.8.0, Python and JavaScript as `[ok]`, and C as
`[ok]` only if gcc is available. The version numbers and paths shown depend on
your machine.

## 3. Run the included program

```powershell
& .\.venv\Scripts\python.exe -m omnic run examples\hello.poly
```

Open [examples/hello.poly](../examples/hello.poly) to see the source. Expected
output:

```text
[python] Python produced 10
[javascript] JavaScript changed it to 30
[python] Python reads 30 [1, 2, 30]
```

Each `[python]` or `[javascript]` line starts a block. Blocks run from top to
bottom. `shared` carries data from one block to the next.

## 4. Look before you run

`inspect` shows what Omnic would do, without running anything:

```powershell
& .\.venv\Scripts\python.exe -m omnic inspect examples\hello.poly
```

It lists each block, its language, and why.

## 5. Leave the headers out

Try the included [examples/headerless.poly](../examples/headerless.poly):

```powershell
& .\.venv\Scripts\python.exe -m omnic inspect examples\headerless.poly
& .\.venv\Scripts\python.exe -m omnic run examples\headerless.poly
```

Inspection shows the evidence behind its language choices. The program
prints:

```text
[python] Python computed the area: 28.27
[javascript] JavaScript made a label: AREA IS 28.27
[python] Python reads the label: AREA IS 28.27
```

It may also print a note explaining a language prediction.

## 6. See Omnic refuse to guess

```powershell
& .\.venv\Scripts\python.exe -m omnic run examples\needs-a-tag.poly
```

The second statement of [examples/needs-a-tag.poly](../examples/needs-a-tag.poly),
`shared["count"] = 7 // 2`, is valid in both languages and means different
things: floor division in Python, a line comment in JavaScript. The neighboring
Python and JavaScript statements give conflicting clues, so Omnic explains the
ambiguity and runs nothing. To try an explicit language tag, make a copy:

```powershell
Copy-Item examples\needs-a-tag.poly third.poly
```

In `third.poly`, change line 2 to `shared["count"] = 7 // 2  # py`.
Run it with `& .\.venv\Scripts\python.exe -m omnic run third.poly`.
Now Python computes 3 and JavaScript reads it.

## 7. Check the verifier

```powershell
& .\.venv\Scripts\python.exe -m omnic verify --self-test
```

Expected:

```text
Self-test passed: 12 known differences found, 10 matching controls passed, 2 incomplete cases reported (24 functions, JavaScript and TypeScript).
```

The test covers known behavioral differences, matching controls, and incomplete
results in Python versus JavaScript and TypeScript. Matching results on these cases are evidence, not a proof of
equivalence on all possible inputs. The [verifier guide](VERIFY.md) explains
how to compare your own files with JSON Lines inputs and replay a difference.

## 8. Optional: use a built wheel or Omnic Studio

A source checkout does not include built installers. If
[GitHub Releases](https://github.com/Vaibhav221207/Omnic-Source/releases)
contains the matching release assets, download the wheel
(`omnic-0.8.0-py3-none-any.whl`) for the CLI and/or the VSIX
(`omnic-studio-0.8.0.vsix`) for the editor. If checksums are supplied, compare
`Get-FileHash` SHA-256 results with them before installing.

To install a downloaded wheel, run these commands from the folder containing it,
in a virtual environment separate from your source installation:

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install .\omnic-0.8.0-py3-none-any.whl
& .\.venv\Scripts\python.exe -m omnic doctor
& .\.venv\Scripts\python.exe -m omnic verify --self-test
```

If release assets are not available, the source-install path remains valid.
To create local wheel and VSIX files yourself, from the source checkout run
`& .\.venv\Scripts\python.exe dev.py build`; see
[Building and releasing](RELEASING.md) for prerequisites and clean-install testing. That command writes packages into
`dist/` and does not publish them.

To install a downloaded or locally built VSIX, open VS Code's Extensions view,
choose **...** then **Install from VSIX...**, and select the actual
`omnic-studio-0.8.0.vsix` file. The packaged extension brings its own runner;
a separate CLI install is optional. Open a `.poly` file, then run **Omnic:
Check Runtimes** from the Command Palette. Press **Omnic: Run Program** or
`Ctrl+Alt+R`. The labelled output appears in the Omnic terminal.

## Next

- [User guide](USER_GUIDE.md) for the full rules.
- [Verifier guide](VERIFY.md) to compare your own implementations.
- [Troubleshooting](TROUBLESHOOTING.md) when a message is unclear.
- Remember: Omnic runs programs with your permissions and is not a sandbox.
