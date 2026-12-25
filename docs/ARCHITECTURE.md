# Architecture

How Omnic 0.1 is put together. The reasoning behind the main choices is in
[PLAN.md](PLAN.md).

## The path of a program

```text
.poly text
   │
   ▼
source.py      split into regions by headers; find inline tags
   │
   ▼
segment.py     find statement boundaries by asking adapters "is this complete?"
   │
   ▼
detect.py      choose a language per statement: explicit → syntax → names →
   │           patterns → same effect → optional classifier; the rest is
   │           "unresolved"
   ▼
plan.py        join statements into blocks; collect problems
   │
   ├──► report.py   inspection as text or JSON          (omnic inspect)
   │
   ▼
engine.py      if the plan has no errors: run blocks in order through workers,
   │           validate shared data between blocks, stop at the first failure,
   │           always clean up
   ▼
output.py      labelled text for people, or JSON events for tools  (omnic run)
```

Everything up to and including `plan.py` only parses text. No user code runs
before `engine.py`, and `engine.py` refuses a plan that has errors.

## Modules

| File | Responsibility |
| --- | --- |
| `cli.py` | The `omnic` command: arguments, reading the file, choosing output. |
| `source.py` | Headers, regions, inline tags, the `Problem` type. No language grammar. |
| `segment.py` | Statement boundaries. |
| `detect.py` | The detection layers. |
| `classifier.py` | The optional classifier command. |
| `plan.py` | Builds the plan: statements, blocks, problems. |
| `report.py` | Inspection and doctor reports. |
| `engine.py` | Runs a plan. |
| `output.py` | Text and JSON-event sinks. |
| `shared.py` | Which values may cross between runtimes. |
| `names.py` | Plain variables that Python and JavaScript both mention: which names cross, and carrying their newest value to each block. |
| `protocol.py` | The JSON-lines worker protocol and reply validation. |
| `procworker.py` | A worker that runs blocks in a separate process. |
| `ordering.py` | Keeps printed output in order when two runtimes call each other directly. |
| `_winjob.py` | Ties worker processes to the coordinator's lifetime on Windows. |
| `errors.py` | Exit codes and error types. |
| `adapters/base.py` | The adapter interface. |
| `adapters/python_adapter.py`, `adapters/javascript_adapter.py`, `adapters/c_adapter.py` | The three adapters. C is header-only and compiles each block. |
| `adapters/content_adapters.py` | HTML and CSS: structure checks, placeholders, adding to `shared`. |
| `adapters/workers/` | Programs that run inside the target runtimes, and `omnic_shared.h`, the C side of shared data. |

## Design choices worth knowing

**The core is language-neutral.** `source.py` through `engine.py` contain no
Python or JavaScript knowledge. A test adds a third toy adapter to prove it.

**Evidence must be about failure.** Local detection accepts only evidence that
a statement cannot work in the other candidate language. Style clues are shown
but never decide. This keeps strict mode from accepting plausible guesses.

**No numbers for local evidence.** Rules are reported as reasons and labelled
`strong` or `hint`. A score would look like a measured probability.

**Pre-flight checks.** Syntax errors and unresolved statements anywhere in the
file stop the run before the first block, so a problem on line 40 cannot leave
lines 1 to 39 half-done.

**Two validations of shared data.** The worker validates so it can speak in
its language's terms; the coordinator validates because it must not trust a
reply. The exception is calls on the direct channel (Windows), which skip the
coordinator to be faster; there only the sending worker checks them (see
[ADAPTERS.md](ADAPTERS.md)).

**Workers stream output.** Output appears while a block runs, and a block that
times out has already shown what it printed.

**Protocol lines carry a random token.** Stray output on a worker's pipe is
passed through as output instead of corrupting the protocol.

**The editor is a thin client.** Omnic Studio contains no detection or
execution logic. It calls `omnic doctor`, `omnic inspect`, and `omnic run` and
renders their JSON, which is specified in [CLI_INTERFACE.md](CLI_INTERFACE.md)
and tested from both sides. To spare users a separate installation, the
`.vsix` carries a copy of the runner made at build time
(`studio/scripts/bundle-runner.js`), so the two are always the same version.
The extension still talks to that copy only through the command line.

## Tests

| Location | Covers |
| --- | --- |
| `tests/test_shared.py` | Portable value rules. |
| `tests/test_source_and_segments.py` | Headers, tags, statement boundaries. |
| `tests/test_detection.py` | Detection layers, strict and permissive mode. |
| `tests/test_adapters.py` | Each adapter through the adapter interface; missing runtimes. |
| `tests/test_content.py` | HTML and CSS: boundaries, placeholders, errors, a one-file website over HTTP. |
| `tests/test_calls.py` | Calls between Python and JavaScript, their errors, and calls for each web request. |
| `tests/test_link.py`, `tests/test_ordering.py` | The direct call channel (secret, a runtime that dies or never answers) and keeping output in order. |
| `tests/test_live.py` | Live handles: identity, changes seen by both, sqlite3, numpy, pandas, requests and a Node.js library, calls back during a call, errors; most also through Omnic. |
| `tests/test_long_running.py` | `await`, timers, threads, servers, stopping. |
| `tests/test_c_adapter.py` | C: data exchange with the other languages, errors, crashes, time limits, build cleanup, missing gcc. |
| `tests/test_run.py` | Whole programs: order, data exchange, stopping, timeouts, cleanup. |
| `tests/test_protocol.py` | Malformed worker replies, using scripted worker processes. |
| `tests/test_adapter_contract.py` | A third, different adapter through the core. |
| `tests/test_classifier.py` | The classifier layer with simulated classifiers; opt-in rules. |
| `tests/test_cli_interface.py` | Exit codes, JSON schemas, events, stopping. |
| `tests/test_examples.py` | Every example behaves as documented. |
| `tests/test_release_files.py` | One version everywhere; no personal data; links resolve. |
| `studio/src/test/` | The extension against the real command, and inside VS Code. |
| `evaluation/` | Separate labelled programs for measuring detection. Not part of the test suite on purpose. |
