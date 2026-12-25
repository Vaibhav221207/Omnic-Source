# Omnic

Omnic runs `.poly` programs made of blocks in several languages and passes
data between them through `shared`. This repository holds the Python runner
(`src/omnic`) and the Omnic Studio VS Code extension (`studio`). Keep changes easy to follow and explain significant decisions in plain language.

## Commands

Run from the project folder in PowerShell. No virtual environment is needed.

- `python dev.py check`: are Python and Node.js found?
- `python dev.py demo`: run the offline header example.
- `python dev.py test`: the Python test suite.
- `python dev.py test-studio`: the extension's tests.
- `python dev.py test-vscode`: the extension inside the installed VS Code.
- `python dev.py inspect examples/headerless.poly --json`: inspect without running user code.
- `python dev.py eval`: the detection evaluation report.
- `python dev.py semantics`: run the Python vs JavaScript/TypeScript difference catalogue (`evaluation/semantics`) in both runtimes.
- `python dev.py bench`: time sharing a value between Python and JavaScript (`--quick` for a short run).
- `python dev.py bench-calls`: row 3 check, calls against a hand-written pipe; exit 1 above 1.6x (`--quick`).
- `python dev.py release-check`, `build`, `trial`: release steps; see docs/RELEASING.md.

## Behaviour to preserve

- Supported languages are exactly those with a tested adapter: Python,
  JavaScript, and C (header-only, compiled with gcc). Never claim more.
- The core (`source`, `segment`, `detect`, `plan`, `engine`) contains no
  language-specific knowledge. That belongs in `src/omnic/adapters`.
- Headers and tags always win. Strict mode is the default and rejects
  statements still unresolved after prediction, and syntax errors, before any
  user code runs.
- The local predictor (on by default, `--no-predict` to disable) decides only
  on clear support, never counts its own predictions as support, and every
  prediction is reported (note on stderr, `predicted` in JSON, editor mark).
- Local detection accepts only evidence that a statement would fail in the
  other language, or that it has exactly the same effect in every candidate
  language (the narrow portable form in docs/ADAPTERS.md). It is reported as
  reasons, never as a probability. A variable that one language defines is not
  evidence against the other (plain variables cross, see below); built-ins and
  names bound by `def`, `class`, `function` or an import still are.
- Data crosses in two ways, both validated in the worker and again in the
  coordinator: explicit `shared`, and plain variables that Python and
  JavaScript both mention (`names.py`). A plain variable is one variable for the
  whole file, the last write wins, and a value that cannot cross fails at the
  line that needs it. Never drop one silently, and never replace a name the
  language already has (`print`, `URL`, `console`).
- A classifier runs only with `--classifier-command`; `--offline` disables it;
  no environment variable enables anything. The editor's automatic inspection
  always passes `--offline`.
- Calls on the direct channel (Windows) are checked only by the sending worker,
  so both workers' checks must match `shared.py` (`CallValueChecks`).
- `live(x)` shares an object itself; every other value is copied. A handle has
  exactly the shape `{"$omnic_handle": n, "owner": language}`, and uses of
  Python objects run on the Python main thread (`tests/test_live.py`).
- Errors name the original `.poly` file and line.
- `omnic verify` (docs/VERIFY.md): values are observed inside each runtime
  before any conversion; the comparison core (`src/omnic/verify`) contains no
  language knowledge (observers live in `src/omnic/adapters`); strict is the
  default and every relaxation is a named contract rule; "incomplete" is never
  reported as "no difference" (`tests/test_verify.py`, `python dev.py semantics`).
- Workers and the scratch directory are cleaned up however a run ends.
- Omnic is not a security sandbox; documents and help text say so.
- The extension is a thin client of the documented JSON interface
  (docs/CLI_INTERFACE.md).

## Working rules

Finish the requested change, add behavioural tests for changes to execution or
detection, run the affected checks, and fix failures caused by the change.
Routine local edits and offline tests may proceed without repeated approval.

Ask before: sending project source to any online service, incurring cost,
publishing anywhere, changing the licence (MIT), or deleting user work.

Do not tune rules to the evaluation set, and do not copy its cases into
`tests/`. See CONTRIBUTING.md.

Report what changed, what was checked, and what remains limited. For a feature,
include a short command and its expected result so the developer can try it.
