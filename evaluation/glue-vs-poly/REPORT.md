# Does Omnic still help when an AI writes the code? (15 Dec 2026)

The owner's question: almost every developer now writes code with AI, and AI
writes glue code between languages in seconds. Is Omnic still worth building?

## Method

- One task, [SPEC.md](SPEC.md): an expense tracker. Python must store data
  (SQLite) and compute statistics; Node.js must run the web server. Same spec
  for both versions.
- The same model wrote both: Codex, gpt-6.3-astra, medium effort, each in a
  fresh session with no knowledge of this project's history, in an empty folder.
  - **standard/**: "connect Python and Node.js the usual way".
  - **poly/**: "use Omnic", learning it only from README.md, docs/USER_GUIDE.md
    and examples/ (not its source or tests), like a new user.
- [acceptance.py](acceptance.py) (21 black-box HTTP checks, including exact
  totals, 10 kinds of bad input and 50 concurrent adds) was written by Claude
  from the spec **before** either version existed, and run unchanged on both.
- [error_check.py](error_check.py) plants the same bug (an undefined name in
  the median line) in a copy of each and records what the developer sees.

Run again: `python evaluation/glue-vs-poly/acceptance.py evaluation/glue-vs-poly/poly`
(or `.../standard`). Each run creates `expenses.sqlite3`; delete it between runs.

## Results

| | standard (Python + Node.js) | poly (Omnic) |
| --- | --- | --- |
| Acceptance checks, first delivered version | **21 / 21** | **21 / 21** |
| Files | 3 code files + RUN.txt | 1 code file + RUN.txt |
| Lines, Python + JavaScript (no HTML) | 165 (85 + 80) | **93** (60 + 33) |
| Lines, HTML page | 119 | 109 |
| Of which glue (spawn, JSON lines, queue, shutdown) | about 35 | 0 |
| AI time to finish | **251 s** | 313 s |
| AI tokens | 35,803 | 33,051 |
| Start command | `node server.js` | `python -m omnic run app.poly` **plus a work-around** (below) |
| Planted bug: what the developer sees | full Python traceback with file, line 51, function and caret; HTTP 500 | one line: `python.monthly_summary failed (line 59): NameError ...` naming the .poly line; HTTP 500 |

Both versions persist data to a SQLite file and both survive the load test.

## What Omnic got wrong in this test

- **Closing stdin does not stop Omnic.** The spec asks that closing the start
  process's input stops everything (how tools and test runners stop a server).
  The AI had to wrap Omnic in a one-line Python work-around in `RUN.txt`.
  This is a real product gap.
- The AI took longer with Omnic (it had to learn it from the docs) and saw two
  "predicted the language" notes it did not need.
- Omnic's error is shorter than a normal Python traceback: it names the line
  but drops the call chain.

## Verdict

**For an AI-written project of this size, Omnic did not clearly win.** Both
versions were correct first time, cost the AI about the same, and the standard
version was finished sooner. Omnic's real gains were smaller code (about 40%
fewer Python and JavaScript lines, one file, no glue) and errors that point at
one file. But the glue it removes is about 35 lines that the AI wrote correctly
on the first try.

So the original pitch ("save developers the time of writing glue") does not
hold when an AI writes the glue. What is left to prove is the cost **after**
the first version: changing the program (a new field must be added on both
sides of a hand-made protocol), reviewing it, and debugging it.

Limits of this test: one task, one model, one run each, on one Windows machine.
It is evidence, not proof.

## Part 2: a change request (same day)

[CHANGE.md](CHANGE.md) asks for a change that crosses both languages: optional
notes, a list endpoint, delete, a category filter on the summary, and page
updates. A fresh Codex session (same model and effort) changed each version,
starting from a git-tracked copy. [acceptance_change.py](acceptance_change.py)
(21 checks) was written before either change; the unchanged version passes only
8 of them. The diffs are in [change/](change/).

| | standard | poly (Omnic) |
| --- | --- | --- |
| New checks, first delivered change | **21 / 21** | **21 / 21** |
| Original 21 checks still pass | **21 / 21** | **21 / 21** |
| Files touched | 3 | 1 |
| Lines added / removed (ignoring whitespace) | 94 / 13 | 102 / 10 |
| AI time | **174 s** | 240 s |
| AI tokens | 34,584 | **27,904** |
| Omnic got in the way? | - | no (one language-prediction note) |

The hand-made protocol cost the standard version only a few lines in the
change: a table of four actions in Python and one special case for the
empty 204 answer in Node.js. The AI handled it without trouble.

## Verdict after both parts

Omnic did not win either part. Both versions were correct first time, both
times. Omnic used about 20% fewer tokens on the change but took longer; the
standard version touched more files but not more lines. The glue that Omnic
removes is real but small, and an AI writes and changes it correctly.

So for small AI-built Python + JavaScript apps, Omnic's advantage is **taste
(one file, less code to read), not measurable time, tokens or bugs**. Not tested
and still open: larger programs, human readers reviewing the code, and
debugging a bug that crosses the language boundary.

## Part 3: learning Omnic from a short skill (same day)

[skills/omnic/SKILL.md](../../skills/omnic/SKILL.md) (3,154 characters, about
800 tokens by estimate) replaces the README, user guide and examples (about
16,000 tokens). A fresh Codex session (same model and effort) built the same
tracker from SPEC.md with only the skill; its log shows it read no other Omnic
file. Result in [poly-skill/](poly-skill/).

| | standard | poly, full docs | poly, skill only | skill only, after fixes |
| --- | --- | --- | --- | --- |
| Acceptance checks | 21 / 21 | 21 / 21 | **21 / 21** | **21 / 21** |
| AI time | 251 s | 313 s | **238 s** | 315 s |
| AI tokens | 35,803 | 33,051 | 32,600 | 42,982 |
| Files | 3 + RUN.txt | 1 + RUN.txt | 2 + RUN.txt (stdin work-around) | **1 + RUN.txt** |

The skill was enough to build a correct program and was the fastest of the
three. Tokens barely moved: in every run most tokens go to the AI's own setup
and testing, not to learning Omnic. The AI again needed a stdin work-around
(`start.py`), which the skill warns about.

**Bug found by this run (reproduced):** a JavaScript variable inside a
function with the same name as a top-level Python name (here `date`, from
`from datetime import date`) makes a call to Python try to share that name, and
the call fails with "Cannot share `date` ... date is a type". The AI worked
around it by renaming the import.

**Re-run after the fixes (ffd2d4f).** The local-name bug is fixed and the skill
now names `--control-stdin`. A fresh session built the tracker again from the
skill alone: 21 / 21, one file, no work-around, no Omnic errors, and it reported
"no gaps" in the skill. It took longer (315 s, 42,982 tokens) because it also
tried, and failed, to screenshot the page in a browser, which has nothing to do
with Omnic. Run-to-run spread of this size means the time and token columns
compare only roughly. [poly-skill/](poly-skill/) now holds this re-run; the
first run's files are in commit d49ee0a.
