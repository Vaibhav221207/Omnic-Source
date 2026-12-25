# Changelog

The `omnic` command and the Omnic Studio extension share one version number.
The extension's own notes are in [studio/CHANGELOG.md](studio/CHANGELOG.md).

## 0.8.0

Not published. Verified on Windows 11 with Python 3.14.3, Node.js 24.14.0,
gcc 15.2.0, and VS Code 1.146.

### `omnic verify`: compare a Python file with its JavaScript/TypeScript twin

- `omnic verify rules.py rules.ts --inputs inputs.jsonl` runs the same inputs
  through every function both files define, in the real runtimes, and reports
  every input where results, thrown errors or changed arguments differ.
- Values are read inside each runtime before any conversion, so NaN vs `null`,
  `-0`, `undefined` keys and big integers are never lost on the way. Strict by
  default; a contract file lists explicit opt-outs (docs/VERIFY.md).
- Three outcomes with their own exit codes: 0 no difference in the inputs tried,
  7 difference found, 8 incomplete (never reported as "no difference").
- Each finding is recorded with a replay command; optional `--max-shrink`
  attempts to simplify the input. `report.html` filters and inspects findings offline.
- Collection matching keeps each observed entry distinct, checks ambiguous
  unordered pairings, and treats opaque keys as incomplete. Oversized raw
  integers and unsupported timeouts receive input errors rather than crashes.
- JavaScript-only verification works with Node.js 20; TypeScript verification
  needs native type stripping and reports a clear runtime requirement when
  unavailable. The full self-test includes TypeScript.
- `--self-test` proves the comparison catches known differences, and
  `python dev.py semantics` holds the rules to the 328-case catalogue.

### Plain variables cross between languages

- A top-level variable that Python and JavaScript both mention is one variable
  for the whole file. No `shared`, header or glue code is needed:
  `total = 6` in Python, `const doubled = total * 2;` in JavaScript.
- The newest value reaches each block just before it runs, and changes come
  back just after, so access inside a block is native speed. The last write
  wins. Changing a list or dictionary in place counts as a change.
- Names that belong to a JavaScript function or block (parameters, `const`,
  `let`, `catch (error)`, `for (const item ...)`) are not top-level variables.
  Before, a request handler's local `date` was mistaken for Python's
  `from datetime import date`, and every call to Python failed.
- Values that cannot cross (functions, classes, modules, connections, sets)
  stop the program at the line that needs them, with the reason. Names a
  language already has (`print`, `URL`, `console`) are never replaced. A
  JavaScript `const` cannot be updated from Python, and the error says so.
- Detection: a variable defined in one language no longer proves that a line
  reading it belongs to that language (built-ins and `def`/`class`/`function`
  names still do). Lines that only use a name that a single language uses are
  predicted, and reported, as before. Evaluation set unchanged (0 wrong
  choices accepted) except two cases whose labels depended on variables not
  crossing (`20-text-building`, `31-chain-with-operator`), now labelled
  "either" and expected to run.
- Live sharing while a server runs works through live objects: a test sends
  200 requests, 20 at a time, to a server in one language, each changing an object
  owned by the other, and no change is lost. Plain `shared` values are still
  copied block by block.
- Detection: after a name is given a dictionary written out in the file,
  `name.field = value` is JavaScript (Python would fail every time), and
  `name["key"] = value` counts as the same in both languages. Both apply only
  while nothing in between could have given the name another object.
- Fixed: a record with a key made of digits, such as `{"b": 1, "7": 2}`, was
  treated as the same in both languages. Built by JavaScript it listed `7`
  first, and Python saw the changed order.
- Known limit: ten plain programs written without headers or `shared` are in
  `tests/test_plain_programs.py`. Nine run; one does not (`balance += 50;` is
  valid in both languages, means the same only for some values, and asks for
  a tag).
- New: `python dev.py bench` times five ways of sharing a value.
- Adapter interface: `shares_names`, `Analysis.local_writes`,
  `Analysis.fails_on_dict`, and the portable effect `store`; worker protocol:
  `imports`, `exports`, `names`, `unshared`.

### Faster calls

- Faster calls (row 3 met): JavaScript calling Python is 1.30 times a hand-written
  pipe (was 1.87), Python calling JavaScript 1.42 times; target 1.6.
- Python and JavaScript now each refuse a dictionary key that is not valid
  Unicode themselves, as Omnic already did.
- A call from JavaScript to Python no longer starts a new thread each time. On
  one machine a read-and-write pair of calls went from about 490 to 290
  microseconds (`python dev.py bench`; a hand-written pipe takes about 100).
- The JavaScript worker compiles each variable read and write once.
- Calls and their answers are passed on as soon as they are read, without
  waiting for Omnic's main thread. In a later comparison (40 rounds of 1,000
  pairs, same machine running slower) a pair went from about 550 to 460
  microseconds: from 3.1 to 2.6 times a hand-written pipe. Printed order around
  calls is unchanged.
- A run no longer hangs while closing when a runtime has stopped reading, such
  as JavaScript in an endless loop being called by Python.
- On Windows, Python and JavaScript now pass calls straight to each other over
  a private pipe; Omnic still runs the blocks and shows the output. In runs of
  15 to 25 rounds of 1,000 pairs, a pair made by JavaScript took 1.44 to 1.58
  times a hand-written pipe (about 150 microseconds; 2.4 to 2.6 times through
  Omnic). Calls made by Python took 1.7 to 2.1 times that same pipe (2.7 to 2.8
  through Omnic).
- New: `python dev.py bench-calls` checks the call speed target (decided 8 Dec
  2026): a call costs at most 1.6 times a hand-written pipe measured in the
  same run, using the median of 9 rounds of 5,000 calls. On 8 Dec: JavaScript
  calling Python 1.89 times (not met), Python calling JavaScript 1.48 times
  (met). These ratios cannot be compared with the earlier ones above: the
  earlier script is gone and the machine ran about twice as fast on 8 Dec.
- Adapter interface: `WorkerContext.relay`, `links`, `order` and
  `sent_directly`; `ProcessWorker(reads_while_writing=..., name=...,
  link_role=...)`; worker protocol: `link`, `after`, `sent`, `wait`.
- Known limits of the direct channel: Windows only; values on it are checked
  once, by the sending program; output that skips the language's own printing,
  such as from a program your code starts, may appear slightly out of place; a
  call that a JavaScript block does not `await` is started before the next
  Python block but may still be running.
- Known limit: Omnic can still hang if it has to send the next block to a
  runtime that never reads again.

### Live objects

- `live(x)` shares the object `x` itself instead of a copy. The other language
  reads, changes and calls it, and each use runs in the language that owns it,
  so both see the same object. A handle that comes back is the original object.
- Results that cannot be copied come back live, so libraries can be used from
  the other language: tested with sqlite3, numpy, pandas, requests (a session
  keeps its cookies) and Node.js `crypto`.
- Python serves uses on its main thread, also while a block waits for a call,
  so a sort key in JavaScript can call back into Python.
- Library numbers (numpy's, for example) are copied when the copy is exact;
  others, such as `Fraction(1, 3)`, are refused. One that comes back unchanged
  keeps its type (`numpy.int64` stays `numpy.int64`); a changed one comes back
  as a plain Python number.
- Fixed: `import numpy` (and anything that loads it, such as pandas) hung in a
  Python block on Windows. The worker now reads Omnic's requests on a pipe of
  its own instead of standard input.
- Adapter interface: `ProcessWorker(private_input=...)`; worker protocol:
  `handle`, `use` and `callable`.
- Known limits: no indexing or looping over a live object; objects are kept
  until the program ends; C cannot use handles.

### Errors through calls point to the right lines

- A failed call is reported at the line that made it, not at the first line of
  the block, also when nobody awaits it.
- Each function in a chain of calls is named with its line.
- JavaScript lines inside called functions are no longer lost when the file is
  run by a relative name.

### Values keep their type and identity

- A Python float stays a float after another language changes it, and values
  another language did not touch keep their types (floats, tuples, key order).
  Earlier builds turned `3.0` into `3`. This also applies to `shared`, and to a
  `double` written by C into an entry that Python held as a float.
- Changing a list or dictionary in place updates the other language's object,
  so a second name for it sees the change; replacing it does not.
- `del`, `delete` and `undefined` are no longer ignored: a block that uses such
  a name stops, instead of reading the old value.
- Worker protocol: `in_place` and `same`; `unshared` types `deleted` and
  `undefined`.
- Calls now carry changed plain variables both ways, including nested calls
  and callbacks after the last block. A value that cannot cross fails at the
  call site. Overlapping increments can still lose updates.
- Known limit: a float stays a float even if the other language meant to make it
  a whole number; use `int()`.

### Calling functions across languages

- JavaScript can call Python: `await python.name(arguments)`. Python can call
  JavaScript: `javascript.name(arguments)`, waiting for async functions.
- Calls work inside blocks and after the last block, so a web server can ask
  the other language for fresh data on every request.
- Arguments and results are copied and checked like shared data. An error in
  the called function reaches the caller with the function's name and line.
- Python now handles calls from JavaScript one at a time on its main
  thread. This fixes the SQLite thread error in the to-do example. Slow
  functions delay other calls. Python can still answer callbacks while it
  waits for JavaScript.
- Calls and live-object operations fail without running only when the Python
  block or call ahead of them has run for 30 seconds (`OMNIC_CALL_WAIT_SECONDS`);
  the error names it. A queue of short calls just waits its turn. An uncaught error stops even a block with no time
  limit.
- Example: `examples/dynamic-site.poly`, a search page whose JavaScript server
  calls a Python function for each search.

### Changed

- The Python worker reads requests in a separate thread.
- Adapter interface: `callable`, `WorkerContext.peers`; worker protocol:
  `call` and `returned`.
- Detection: `python` is a known name in JavaScript and `javascript` in
  Python.

### Known limits

- `shared` is not updated by calls.
- C functions cannot be called, and C cannot call out.

## 0.7.0

Not published. Verified on Windows 11 with Python 3.14.3, Node.js 24.14.0,
gcc 15.2.0, and VS Code 1.146.

### Pages: HTML and CSS

- **HTML and CSS blocks**, found without headers. HTML runs from a tag until
  every tag it opened is closed; CSS is a run of rules.
- Running one fills `{{ placeholders }}` from `shared` (`{{ }}` made safe for
  HTML, `{{{ }}}` as it is, lists and records as JSON) and adds the result to
  `shared["html"]` or `shared["css"]`.
- `#id {` at the start of a line is a CSS rule, not a comment.
- Unclosed tags and missing placeholders are reported with their lines.
- Example: `examples/website.poly`, a complete small site in one file with no
  headers.

### Changed

- Error messages list only the languages a statement could have been meant as.
- Adapter interface: `tag_marker` may be None, `starts_statement`,
  `SyntaxCheck.relevant` and `.claimed`.
- JavaScript: a `<!-- ... -->` line is recognised as a comment.

## 0.6.0

Not published. Verified on Windows 11 with Python 3.14.3, Node.js 24.14.0,
gcc 15.2.0, and VS Code 1.146.

### Programs that keep running

- After the last block, a program keeps running while a runtime still has work
  to do: a JavaScript server or timer, or a Python non-daemon thread. Output
  keeps appearing with its language label. Omnic notes that the program is
  still running; Ctrl+C stops it with exit code 130.
- JavaScript blocks may use **`await`** at the top level. Declarations in such
  a block are still visible to later blocks.
- `--timeout 0` means no time limit, for blocks that never return.
- An error in background JavaScript work stops the program, including after
  the last block.
- Python output from threads is safe to interleave.
- Example: `examples/web-server.poly`, a small website with no headers.

### Detection

- Prediction: a name that only one language is known to have now outweighs
  the surrounding code, including when the firm name rule is switched off by
  `eval` or a star import.
- `this` inside a class or function body no longer switches JavaScript name
  evidence off.

### Interface

- `run --events`: new `serving` event; `output` events have `index: null` for
  background output. `interrupted` runs print "stopped" instead of an error.
- Adapter interface: `Worker.finish()`, `WorkerContext.inbox` and `route`.
  Worker protocol: `finish` request and `drained` event.

### Known limits

- A server handler cannot yet call a function in another language (added in
  0.8).
- In a block that uses `await`, `var` inside nested braces is not visible to
  later blocks.

## 0.5.0

Not published. Verified on Windows 11 with Python 3.14.3, Node.js 24.14.0,
gcc 15.2.0, and VS Code 1.146.

### Local prediction: most files need no headers or tags

- New layer: lines still open after the rules are **predicted** from the code
  just before and after them and clues inside them, such as `// 2` reading as
  division. A prediction needs clear support, never builds on another
  prediction, and is always reported: one note on standard error per run,
  `predicted` in inspection JSON, a blue mark in the editor. Tags and headers
  still override it. `--no-predict` turns it off.
- New rule: a statement that would **certainly fail** in one language, such as
  text + number in Python, is not that language.
- Runs offline at no cost; no AI service is used.

### Interface

- Problem severity `info` and kind `predicted`; methods `predicted` and
  `failure`; `notices` in the `start` event. Interface version stays 1:
  readers must already ignore unknown values and fields.
- Adapter interface: `failures`, and evidence strength `likely`.

### Evaluation

- Cases 32-37 and the `context:<language>` label. Runs 7 and 8 in
  [evaluation/REPORT.md](evaluation/REPORT.md): every context-only line
  predicted as a reader would, no wrong choices against clear labels, and 3
  statements labelled ambiguous now predicted rather than asked about.

### Known limit

- A line valid in both languages with no clue of its own takes the language
  around it. If that is not what you meant, the meaning can differ silently.
  Check the notes, or turn prediction off.

## 0.4.0

Not published. Verified on Windows 11 with Python 3.14.3, Node.js 24.14.0,
gcc 15.2.0, and VS Code 1.146.

### Better C

- **Nested records and lists** in C blocks, through paths such as
  `"/config/sizes/2"`: `shared_path_int`, `shared_path_num`, `shared_path_str`,
  `shared_path_bool`, `shared_path_len`, `shared_path_key`, `shared_path_has`,
  `shared_path_is_null`, the matching `shared_path_set_*` functions,
  `shared_path_new_record`, `shared_path_new_list`, and `shared_path_delete`.
  Messages name the exact place, such as `shared["config"]["sizes"][5]`.
- **Crash lines**: a crash in a C block is reported at the line where it
  happened, with the function's name if it was a function in the block. A
  crash inside a C library function still falls back to the block's first
  line. Needs 64-bit Windows and gcc's `addr2line`.
- C blocks are compiled with debug information (`-g`).
- Blocks that include `<windows.h>` keep working: Omnic's crash capture uses
  names that cannot clash with it.

## 0.3.0

Not published. Verified on Windows 11 with Python 3.14.3, Node.js 24.14.0,
gcc 15.2.0, and VS Code 1.146.

### Fewer labels, round 2

- Plain variables: `mode = "fast"` or `size = width` now counts as the same in
  both languages. All such lines that share a variable are placed together, in
  the language of the other code that uses the variable.
- Names used inside function bodies now count as uses, so `limit = 10` before a
  Python function that reads `limit` is placed in Python.
- `X.reverse()` on a shared entry or a variable is the same in both languages.
- Omnic still asks when the other code is undecided, both languages use the
  name, nothing creates a name that is read, the name is a built-in, or the
  file uses `eval`, `exec`, or star imports.

### Adapter interface

- `Analysis.deferred_reads`, and the portable effect form gains `assign`,
  `call`, and `var`. See [docs/ADAPTERS.md](docs/ADAPTERS.md).

### Evaluation

- Seven new cases (25-31). Runs 5 and 6 in
  [evaluation/REPORT.md](evaluation/REPORT.md): 7 unnecessary questions before,
  none after, no wrong choices.

## 0.2.0

Not published. Verified on Windows 11 with Python 3.14.3, Node.js 24.14.0,
gcc 15.2.0 (MinGW-w64), and VS Code 1.146.

### New

- **C**, as a third language, compiled with gcc. C is header-only (`[c]`):
  never guessed for unlabelled lines and never an inline tag. Each block is the
  body of `main()`, compiled into its own program; variables do not carry over
  between C blocks. Shared data through `shared_*` functions. gcc checks every
  C block before anything runs. A missing gcc affects only `[c]` blocks.
- **Fewer labels needed.** A statement that does exactly the same thing in
  every candidate language, such as `shared["limit"] = 10`, is no longer
  refused in strict mode. It joins the neighbouring code, and inspection
  reports the method `equivalent`. Statements whose meaning can differ, such as
  `7 // 2` or `2.0`, are still asked about.

### Changed

- Adapters may be header-only (`detectable`) and may describe a statement's
  portable effect (`effect`). See [docs/ADAPTERS.md](docs/ADAPTERS.md).
- `omnic doctor --json`: `ok` now covers the runtimes every file needs; the new
  `all_available` covers every runtime, including gcc. Language objects gain
  `detectable`, and `tag` is null for header-only languages. Interface version
  stays 1; see [docs/CLI_INTERFACE.md](docs/CLI_INTERFACE.md).
- Inspection lists only detectable languages as candidates for unlabelled
  lines.

### Evaluation

- New label `either` for statements with the same effect in every language,
  four relabelled statements, and four new cases. See
  [evaluation/REPORT.md](evaluation/REPORT.md), runs 3 and 4.

### Omnic Studio

- Runs show in an **Omnic** terminal tab by default, coloured by language;
  `Ctrl+C` there stops the run. See [studio/CHANGELOG.md](studio/CHANGELOG.md).

## 0.1.0

First release candidate. Not published anywhere. Verified on Windows 11 with
Python 3.14.3, Node.js 24.14.0, and VS Code 1.144.1.

A new implementation. The earlier Polyglot Runner prototype was used as a
reference for behaviour, not as source. Released under the MIT licence.

### Runner

- `omnic run`, `omnic inspect`, and `omnic doctor`.
- Two language adapters: Python and JavaScript (Node.js), behind a documented
  adapter interface.
- Headers (`[python]`, `[javascript]`, aliases, `[auto]`) and inline tags
  (`# py`, `// js`).
- Detection for unlabelled statements from syntax, names, and patterns. Strict
  mode is the default: unresolved statements and syntax errors stop the run
  before anything executes. `--permissive` guesses with warnings.
- Explicit `shared` data with validation in the worker and again in the
  coordinator.
- Output shown as it is produced, labelled by language.
- Errors with original file lines and a call trace, including functions from
  earlier blocks.
- Per-block time limit; stop at first failure; workers and temporary files
  cleaned up on success, failure, timeout, interruption, and when the runner
  itself is killed (Windows).
- Machine-readable output: `inspect --json`, `run --events`, `doctor --json`,
  interface version 1.
- Optional `--classifier-command`, off by default; `--offline` disables it.

### Omnic Studio

- VS Code extension; see [studio/CHANGELOG.md](studio/CHANGELOG.md). It ships
  with a copy of this same runner, so it needs no separate installation.

### Differences from the prototype

- No built-in client for a hosted classifier. See
  [docs/PRIVACY.md](docs/PRIVACY.md) for the reasons.
- No automatic sharing of global variables. Explicit `shared` is the only mode.
- No numeric confidence for local detection; reasons and the labels `strong`
  and `hint` instead.
- Name evidence is broader: it covers built-in names and later uses, not only
  plain assignments.
- A line holding only `[name]` with an unknown name is an error.
- Syntax errors anywhere stop the run before it starts.
- Output is streamed while a block runs.

### Evaluation

- A separate set of 20 labelled programs with a first-run report in
  [evaluation/REPORT.md](evaluation/REPORT.md). It is small and was written by
  the same author as the rules, so it is not an accuracy claim.

### Known limits

- Python and JavaScript only.
- JavaScript blocks are synchronous scripts: no `import`, no top-level `await`,
  background work is not waited for.
- No interactive input.
- Detection is experimental.
- Not a security sandbox.
- The extension uses a placeholder publisher.
- The CI workflow has not been run.
