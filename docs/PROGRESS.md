# Progress log

A running record of the work towards the owner's goal, newest entry last. Each
finished milestone is one local commit, so any of them can be undone on its
own. Nothing has been pushed or published.

## The goal

Stated by the owner on 13 November 2026:

> A tool every developer can use to build a whole website. In the end it can
> run a whole working website, or any program that is possible today, and it
> needs zero headers.

## Roadmap

| Version | What it adds | State |
| --- | --- | --- |
| 0.1 | Runner, Python and JavaScript, VS Code extension | done, `42cc581` |
| 0.2 | C blocks, fewer labels, terminal output | done, `1ea1fb9` |
| 0.3 | Fewer labels, round 2 | done, `ea45dff` |
| 0.4 | Better C: nested data, crash lines | done, `e268a46` |
| 0.5 | Local language prediction | done, `a763e54` |
| 0.6 | Programs that keep running: web servers, timers, `await` | done, `db8d5b1` |
| 0.7 | HTML and CSS blocks, found without headers | done, `885e10e` |
| 0.8 | Calling functions across languages (for dynamic websites) | done |
| 0.9 | C without a header; keyboard input | planned |
| later | Projects with several files; CI on GitHub; publishing | needs the owner |

## Why this order

A website needs three things Omnic 0.5 cannot do:

1. **Stay running.** A server must keep answering after the last line of the
   file. Today Omnic stops every runtime when the last block ends, and a block
   that runs longer than 30 seconds is stopped. That is 0.6.
2. **Pages.** HTML and CSS are part of every site, and should sit in the same
   file without labels. That is 0.7.
3. **Live answers.** A page that changes per visitor needs the server (say,
   JavaScript) to call logic in another language (say, Python) while it runs.
   Blocks only pass data once, top to bottom. That is 0.8.

## Decisions made while the owner was away

These are choices I had to make to keep going. Each is easy to change; say so
and I will.

- **0.6: a failing background task stops the whole program.** An exception in
  a JavaScript request handler ends the run, as it would end Node.js. The
  alternative is to log it and keep serving.
- **0.6: Ctrl+C on a running server is not an error.** It prints "stopped" and
  exits with code 130.
- **0.6: the time limit stays at 30 seconds per block by default.** A block
  that never returns needs `--timeout 0`. The alternative is no limit by
  default.

- **0.7: all HTML in a file is one page.** Each HTML block is added to
  `shared["html"]`, and CSS to `shared["css"]`. The alternative is named pages.
- **0.7: placeholders are `{{ name }}` (safe) and `{{{ name }}}` (as is)**,
  with no loops or conditions. Lists are built in code.
- **0.7: HTML tags must be closed** so Omnic can tell where a page ends.

- **0.8: calls are written `await python.name(...)` and `javascript.name(...)`.**
  Those two names are reserved. From JavaScript a call always returns a
  promise.
- **0.8: calls copy their values**, like `shared`. To share an object itself,
  use `live()` (below).
- **0.8: plain variables cross between Python and JavaScript** (decided 21 Nov
  2026). A name both languages mention is one variable for the file; the last
  write wins; it is copied at block boundaries, so access inside a block is
  native speed. Values that cannot cross fail at the line that needs them.
  Detection no longer treats a variable defined in one language as proof the
  other language cannot use it. Live sharing (a change seen at once while both
  run) is not built.
- **Live handles (7 Dec 2026, row 5), decided while the owner was away:**
  `live(x)` is written by hand; it is not automatic, because plain variables
  and `shared` copying is what existing programs expect. A result of a use that
  cannot be copied becomes live by itself, so libraries chain (`db.execute`
  gives a cursor). Python serves uses on its main thread only, because
  `sqlite3` and many C libraries require it. Objects are never released before
  the run ends; releasing needs the other side to say when it is done. A Python
  method read from another language costs two trips (read, then call); caching
  that it is a method could go stale. Library numbers are copied when exact.

- **Types and identity (30 Nov 2026): a Python float stays a float.** JavaScript
  has no int/float difference, so a whole number coming back into a float keeps
  being a float. The alternative is to give Python an `int`.
- **Changed in place stays in place.** The receiving language updates its
  existing list or object, so a JavaScript `const` list can now be changed from
  Python (replacing it is still an error). The alternative is a new copy at
  every hand-over, which silently loses `b = a`.
- **Types with no exact partner are still refused**, not converted (bytes,
  dates, big integers, `NaN`). Converting them would change the data format that
  `shared`, C blocks and the editor read.

- **Call speed target (decided by the owner, 8 Dec 2026): at most 1.6 times a
  hand-written pipe measured in the same run.** Checked by
  `python dev.py bench-calls` (see the log). Before the decision:
  The aim was a call pair of about 100 microseconds, about as fast as a
  hand-written pipe. The direct channel (approved and built, see the log) gets
  a pair made by JavaScript to about 150, which is 1.44 to 1.58 times the pipe
  measured in the same run; calls made by Python are 1.7 to 2.1 times that pipe.
  100 microseconds is not met. Because timings on this machine vary by almost a
  factor of two, a target stated as "at most 1.6 times the pipe in the same run"
  would be steadier; the JavaScript direction meets it, the Python one does not.
  Measured fairly, against a hand pipe driven from Python, Python calling
  JavaScript is 1.89 times (16 rounds, 7 Dec). A trace of one call (about 58
  microseconds): 29 in the pipe both ways, 7 in JavaScript, 21 in Python, of
  which 8 is waking the waiting thread. Letting the calling thread read its own
  answer could save about 8 to 14 per call; it needs a second channel with its
  own ordering rules, so it is not built.

*(more entries are added below as milestones finish)*

## Log

### 13 November 2026

- 0.5.0 committed (`a763e54`). Started 0.6.
- 0.6.0 finished: programs keep running after their last block, JavaScript
  `await`, `--timeout 0`, and `examples/web-server.poly`, a headerless website
  served over HTTP. Tests fetch pages from JavaScript and Python servers.
  Reworked how runtimes report to the runner (one shared inbox), which 0.8
  needs for calls between languages.
- 0.6.0 committed (`db8d5b1`).
- 0.7.0 finished: HTML and CSS blocks without headers, placeholders filled
  from shared data, and `examples/website.poly`: Python data, an HTML page,
  CSS, and a JavaScript server in one file with no headers. A test fetches the
  page and its style sheet over HTTP.
- 0.7.0 committed (`885e10e`).
- 0.8.0 finished: Python and JavaScript can call each other's functions while
  the program runs. `examples/dynamic-site.poly` is a search page whose
  JavaScript server calls Python for every search; a test runs searches over
  HTTP. With 0.6 to 0.8 a working, dynamic website now fits in one file with
  no headers.

### 30 November 2026

- 0.8.0 tested and committed (`c1aedf7`).
- Values keep their type and identity across languages, and a name that loses
  its value is no longer left stale. `tests/test_conversion.py` holds the cases.
- Errors through calls name the calling line and every step of a chain
  (`tests/test_error_lines.py`). Handles for objects are still not built.

### 3 December 2026

- Fast relay: the threads that read the runtimes' output now pass calls and
  answers straight on. Only messages for the *other* runtime go this way;
  anything going back to the sender still goes through the main thread, because
  a reader writing to its own runtime can freeze both. This rests on the Python
  worker always reading its input. 40 rounds of 1,000 call pairs: 549 to 463
  microseconds per pair, hand-written pipe 176 (faster in 36 of 40 rounds).
  `tests/test_calls.py` (`CallTraffic`) covers floods of calls, printed order,
  a runtime dying mid-call and a runtime that stops reading.
- Calls made faster: a pair of calls about 490 to 290 microseconds. The target
  of about 100 is not met (see the open decision above). Hand-over time between
  blocks showed no measurable change; repeated runs vary too much on this machine.
- Plain programs: nine of ten now run. `inventory.pears = 7;` is no longer
  guessed as Python. `balance += 50;` still asks for a tag, on purpose: it means
  the same only for some values (numbers, with whole numbers only up to 2**53),
  so placing it needs the value of `balance` at that point, which Omnic does not
  track. Adding that tracking
  for one program would be guesswork dressed as a rule.

### 5 December 2026

- Direct call channel (Windows): Python listens on a named pipe with a secret
  new for each run, JavaScript connects, and calls and answers no longer pass
  through the coordinator. Printed order is kept by counting output: with one
  program's output read slowly on purpose, 598 of 602 lines came out wrong
  without the counting and 0 with it.
- Found while checking it: calls that a JavaScript block did not await could
  reach Python after the next Python block had started. A block result now says
  how many were sent and Python starts them first
  (`tests/test_calls.py`, `test_calls_nobody_awaited_arrive_before_the_next_block`).
  The change has no measurable cost.
- The workers now both refuse a dictionary key that is not valid Unicode
  (`717b0ac`); on the channel nobody else checks.

### 7 December 2026

- Row 5, live handles: `live(x)` in Python and JavaScript, uses of an object
  run in its owner, a handle that comes back is the original object.
  `tests/test_live.py` (36 tests; most also run with the direct channel off) covers
  sqlite3, numpy, pandas, requests and Node.js `crypto`, a JavaScript sort key
  calling back into Python, 30 uses at once, and errors with their line.
- Found on the way: `import numpy` hung in every Python block on Windows,
  because the worker's request reader kept a read waiting on standard input and
  Windows then holds back other questions about it. Requests now come on a
  pipe of their own; a test asks that question and fails on the old code.
- Calls are about 2 microseconds per pair slower than before handles (within
  noise). Python calling JavaScript is 1.89 times a Python-driven hand pipe.
  Handing over a list of 100,000 numbers: +0 to 2 %; small hand-overs vary too
  much on this machine to show a difference.
- Fixed after review: a numpy number that JavaScript did not change came back
  as a plain Python number (it was refused before handles, so this was new).
  Unchanged library numbers now keep their type; a test fails on 9c9f3a8.
- Row 8, first check: `LiveSharingUnderLoad` in `tests/test_live.py`. A
  JavaScript web server gets 200 requests, 20 at a time, and each one changes a live
  Python object; then the same with a Python server and a JavaScript object.
  Every request sees its own count (1 to 200), none lost or repeated. Built
  from what row 5 already gives; no product code changed. Done the racy way
  (`counter.n = (await counter.n) + 1`), 200 requests left 42 (one run); the
  Python side done the same way left 144: both tests catch it, and the user guide now says to change through the owner's
  method. Still open for row 8: plain `shared` values while both run (a
  call's change to a plain variable is overwritten when the calling block
  ends). Not checked under load: the path through the coordinator (used
  where the direct channel is off, such as macOS and Linux); these tests start
  a separate `omnic run`, which on Windows always uses the direct channel.

### 8 December 2026

- Row 3: the owner chose the target "at most 1.6 times a hand-written pipe in
  the same run". `tools/bench_calls.py` (`python dev.py bench-calls`) measures
  both directions against a lean pipe (one JSON line per call, the receiving
  side calls one function) and fails above 1.6. With rounds of 1,000 calls
  single rounds swung by about 0.4 and a 3-round `--quick` run even gave the
  opposite verdicts, so the full run now uses 9 rounds of 5,000 calls (chosen
  before looking, run once): JavaScript calling Python 1.89 times (rounds 1.79
  to 2.02), NOT met; Python calling JavaScript 1.48 times (1.34 to 1.58), met.
  Meeting it for JavaScript calling Python needs about 15 per cent off a call
  (about 9 microseconds of 57).
- The verdict is the reverse of the one written before the decision (then the
  JavaScript direction met 1.6 and the Python one did not). Why the ratios
  moved is not known: the earlier script is gone and the machine ran about
  twice as fast today (a Python call to JavaScript took 127 microseconds on 7
  Dec, 57 today).
- Tried: passing the job of reading the link to a spare thread and answering
  the call on the thread that read it. No gain (still about 1.7), most likely
  because on Windows the woken thread then waits for Python's global lock.
  Reverted. Answering a call on the reading thread itself, with no hand-over,
  gave 1.43 against 1.77 in the same short runs (about 12 microseconds less), but then a slow Python function called from
  JavaScript would hold up every other call until it finishes; that trade is
  the owner's to make, so it is not built.
- Row 8, plain variables: written up as a plan in `docs/PLAN.md` ("Plan:
  plain variables during calls"), not built. Found while checking: a call
  also reads stale values, not only loses its changes (the user guide said
  only the second). Four expected-failure tests in `tests/test_conversion.py`
  show each wrong answer (old/new, 0/3, 11/16, 0/1).

### 15 December 2026

- Row 8, option A. A function now sees the caller's latest plain variables,
  and its changes come back with the answer. Previously JavaScript could
  set a total to 10, call Python to add 5, then add 1 and get 11. It now
  gets 16. This works through Omnic and over the Windows pipe.
- `DuringACall` and `DuringACallThroughOmnic` in `tests/test_conversion.py`
  cover nested calls, callbacks after the last block, errors at the call
  line and Omnic's own copy. With 200 requests, 20 at a time, the JavaScript
  server used to see 0 even though Python had counted 200. It now sees 200.
  Python protects the increment with a lock. A call can change a running
  block's variables, and two overlapping increments have no such protection
  unless the program provides it.

- Python call thread fix. The to-do site opened SQLite on one thread and
  tried to use it on others. Calls now use the thread that ran the blocks.
  The test that used to see 20 Python functions running at once now sees
  one. The site accepts all 40 concurrent adds. A slow call holds up the
  next one, so the old test requiring calls to overlap was replaced with
  one that checks both answers and the order of execution.
- Python answers callbacks while waiting for JavaScript. Otherwise a call
  waits for the block or earlier function to finish. It fails without
  running only when the block or call ahead of it has run 30 seconds (the
  error names it). Claude's review: Codex's first version failed calls queued
  behind short calls after 5 s (a web server would have refused visitors);
  Claude's first correction then let a stuck call hang every queued call; the
  final rule times the code ahead, not the queue. Both cases have tests. Tests cover both transports,
  including a Python block waiting indefinitely for the very call that
  cannot start.
- Row 3 met (15 Dec 2026, built by Codex, checked by Claude). Official
  `python dev.py bench-calls` (9 rounds of 5000, machine otherwise quiet):
  JavaScript calling Python 1.30 times a hand pipe (rounds 1.21 to 1.46, was
  1.87), Python calling JavaScript 1.42 times (1.36 to 1.65). Target 1.6.
  Codex's trace of one JavaScript-to-Python call went from 82 to 46
  microseconds: fewer JSON passes, no output flush when nothing was printed,
  and when the Python main thread is idle it reads the next direct call itself
  instead of waiting for a thread hand-over (Windows direct channel only).
  Python calls still run one at a time on the main thread.
