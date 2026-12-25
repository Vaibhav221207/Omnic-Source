# Omnic 0.1 product and architecture plan

Written 12 November 2026, before implementation. It records what the first
release is, how it is put together, and which earlier notes it departs from.

## Product

Omnic runs one `.poly` program whose blocks are written in different languages.
Each block runs in its own runtime and the blocks exchange data through an
explicit `shared` container.

The first release contains two things:

1. `omnic`, a command-line runner (`run`, `inspect`, `doctor`).
2. Omnic Studio, a VS Code extension that edits, inspects, and runs `.poly`
   files by calling the `omnic` command.

Supported languages in 0.1: **Python and JavaScript (Node.js)**. No other
language is claimed. A language counts as supported only when it has an adapter
with tested setup, execution, data exchange, errors, timeouts, and cleanup.

## Architecture

```text
.poly text
   │
   ▼
source.py        headers, inline tags, lines            (no language knowledge)
   │
   ▼
segment.py       statement boundaries, using adapter syntax checks
   │
   ▼
detection/       header → tag → syntax → names → patterns → optional classifier
   │
   ▼
plan.py          blocks in file order + problems         (nothing has executed yet)
   │
   ├── report.py     inspection text / JSON  ──────────►  Omnic Studio
   ▼
engine.py        start workers, run blocks, validate shared data, clean up
   │
   ▼
adapters/        one adapter per language: runtime check, syntax, worker
```

The core never names Python or JavaScript. Everything language-specific sits
behind the adapter interface in `src/omnic/adapters/base.py`, documented in
[ADAPTERS.md](ADAPTERS.md).

### Adapter interface (first release)

An adapter describes:

| Question | Adapter member |
| --- | --- |
| What is the language called? | `name`, `aliases`, `display_name`, `tag_marker` |
| Is the runtime or compiler installed? | `find_runtime()` and `requirements` |
| Is this text a complete statement? Where is the error? | `analyze()` → `SyntaxCheck` |
| Which names does it read and define? | `analyze()` → `reads`, `writes`, `builtin_names` |
| What local evidence points to this language? | `analyze()` → `evidence`, `notes` |
| How does a block run? | `start_worker()` → `Worker.run_block()` / `close()` |
| Does state persist between blocks? | `persistent_state` |
| Does it need a build step or temporary files? | `needs_build`, `WorkerContext.scratch_dir` |

Workers receive a block, its original file name and line, and a copy of the
shared data. They return output, then either the updated shared data or an
error with an original-file line. The two first adapters use a small
JSON-lines process protocol (`procworker.py`); an adapter for a compiled
language may implement `Worker` differently, for example compile-then-run.

### Detection layers

1. Explicit headers (`[python]`, `[js]`) and inline tags (`# py`, `// js`).
2. Syntax: a statement that only one installed language accepts.
3. Local evidence that the statement cannot work in the other language:
   - names: a name it reads exists in only one runtime;
   - patterns: a method or access form only one language has.
4. Optional classifier command, only with an explicit flag, never with
   `--offline`.

Strict mode is the default. Anything still unresolved is reported with its
candidates and reasons, and nothing runs. `--permissive` guesses with warnings.
Local evidence is reported as labelled rule evidence ("strong", "hint"), never
as a probability.

### Stable interface for the editor

Omnic Studio only uses `omnic inspect --json`, `omnic run --events`, and
`omnic doctor --json`. Their schemas and exit codes are documented in
[CLI_INTERFACE.md](CLI_INTERFACE.md) and covered by tests on both sides.

## Conflicts with earlier notes, and how this plan resolves them

| Earlier note | This release | Why |
| --- | --- | --- |
| Roadmap: evaluate detection before building an editor. | Builds both, and ships an evaluation set with its first-run report. | The release brief asks for the editor now. |
| Prototype had experimental `--sharing automatic`. | **Returned on 21 Nov 2026, by the owner's decision, as the default and with no flag:** plain variables that Python and JavaScript both mention cross at block boundaries (`names.py`). `shared` still works. | The first release left it out because it doubled the test matrix and the JavaScript `const`/`let` behaviour was never dependable. Now `let`, `var` and `const` are handled explicitly (a `const` cannot be updated from the other language, and the error says so), and the benchmark and evaluation guard the cost. |
| Prototype shipped Jev and Mercury clients. AGENTS.md says to keep Mercury's fixed free model. | No hosted provider is built in. Layer 4 is a user-supplied classifier command. | On 12 Nov 2026 the Mercury Decide free-model page returned 404, and Jev pricing and privacy terms could not be confirmed from first-party pages. The brief forbids shipping unverified API behaviour. |
| Prototype reported a numeric "confidence" for local rules. | Local evidence is labelled "strong" or "hint" with reasons. | A number invites reading it as accuracy. |
| Shared Obsidian notes (`MEMORY.md`, `NOW.md`, `PROTOCOL.md`). | Not used. | The files do not exist on this machine. |

## Decisions the owner still has to make

1. Licence. Decided on 13 November 2026: MIT. The copyright line names
   the public repository attribution, "Vaibhav221207".
2. Marketplace publisher ID for Omnic Studio (a placeholder is used locally).
3. Whether a hosted classifier should be built in, and which one.
4. Whether automatic sharing should return. Decided on 21 November 2026: yes,
   as plain variables (see the table above).
5. Whether and where to publish. Nothing is published by this work.

## Plan: plain variables during calls (row 8, written 8 Dec 2026)

Option A was implemented on 15 December. The text below records the original
plan. See [the user guide](USER_GUIDE.md#plain-variables) for the current rules.

### The problem

Plain variables are copied only when a block starts and ends. A call between
languages happens in the middle of a block, so today:

| What the program does | Should print | Prints |
| --- | --- | --- |
| JavaScript sets `label = "new"`, then calls Python's `show()`, which returns `label` | new | old |
| JavaScript calls Python's `bump()` (adds 1 to `count`) 3 times, then prints `count` | 3 | 0 |
| JavaScript sets `total` to 10, calls `add(5)`, then adds 1; Python prints `total` | 16 | 11 |
| A JavaScript block only calls `bump()`; the next JavaScript block prints `count` | 1 | 0 |

Every one is silently wrong. Each has an expected-failure test in
`tests/test_conversion.py` (`DuringACall`); when the fix works they report
"unexpected success" and the marks come off.

### Options

**A. Carry changed variables with every call and every answer (recommended).**
The workers already find which plain variables changed (`collect_exports`,
which compares each value with the text last sent) and already apply values
(`apply_imports`). A call would do at its edges what a block does at its
edges:

1. The caller sends, with the call, the plain variables it changed since it
   last sent them.
2. The called side sets them, runs the function, and sends back, with the
   answer, the ones it changed.
3. The caller sets those before the call's result is used.
4. At the end of the block, values that arrived through calls are reported to
   Omnic as well, so the next block of any language gets them (row 4 of the
   table), and Omnic notes that both languages already hold that version, so
   nothing is sent twice and `b = a` stays one object.

Cost: only names that both languages mention are looked at, and only changed
ones travel. A program with no such names (like the row 3 speed check) pays
nothing. A program that shares a big list pays, on both sides of every call,
one copy of it to text to see whether it changed: about 2.5 ms per side for
100,000 numbers on this machine (measured 8 Dec), so about 5 ms per call.

**B. Like A, but only for the names the called function mentions** (found by
each language's parser, as blocks are). Cheaper with big shared lists, but a
function that changes a variable through another function, `globals()` or
`eval` would be missed, which is the same silent error again. Can be added
later on top of A as a speed-up, keeping A as the fallback.

**C. Refuse instead of fixing.** Stop the program with a clear message when a
call changes, or reads, a plain variable that the other language also uses.
Never wrong and cheap to build, but ordinary code stops working; the user has
to return values or use `live()`.

### Decisions for the owner

1. A, B or C. Recommended: A now, B later only if a measured program needs it.
2. Calls that arrive while the other language is running a block (a server, or
   a thread): with A, a call's values are set when the call starts, so a
   running block can see a variable change under it, as with two threads in
   one language. Recommended: allow it and document it; the alternative is to
   make such calls wait for the block to end, which can hang a program that
   waits for its own call.
   **Changed 15 Dec 2026 for Python:** to fix the sqlite3 thread bug, a call
   into Python now waits for the running Python block or call (one thread,
   as in plain Python). The hang is prevented instead: a call gives up with an
   error naming the code ahead of it once that code has run 30 seconds.
   JavaScript is unchanged (it can serve calls while its block awaits).

### Build steps (after the owner picks A)

1. The run message gives each worker the list of names that cross
   (`Names.crossing`), so a worker knows what to look at.
2. Python and JavaScript workers: steps 1 to 3 above on both paths, the direct
   channel and through Omnic; `protocol.py` checks the new `names` field.
3. Block results carry the values that came through calls; `Names.accept`
   records which languages hold each version.
4. Tests: the five `DuringACall` cases pass; one more with a JavaScript server
   and plain variables (row 8's load test without `live()`); one showing a
   value that cannot cross fails at the call's line; `python dev.py
   bench-calls` unchanged within noise.
5. Docs: USER_GUIDE "A call does not refresh variables" is replaced by the new
   rule; README, ADAPTERS (protocol), CHANGELOG, PROGRESS.

Rough size: like row 5's first half; one long session.

### Second review (15 Dec 2026, Codex gpt-6.3-astra, read-only)

Agrees with A. Codex predicts (not run) that A and B pass all five
`DuringACall` tests and C passes none. Points the build must also cover; the
Claude checked that the code named in the first two exists; the effects
described are Codex's reading, not yet shown by a test:

- Calls already run on reused threads in Python (`python_worker.py`
  `start_call`), and JavaScript yields at `await`: changes need their own
  bookkeeping, never a lock held while user code or a nested call runs.
- JavaScript's "last seen" cache (`javascript_worker.cjs`, the `lastSeen` map)
  marks a change as sent once Omnic has it, even if the other worker never
  got it: track delivery per receiving language, not once.
- Nested calls (Python -> JavaScript -> Python) carry changes at every step.
- Calls can arrive after the last block (callbacks, servers); block-end
  reporting alone misses them.
- Two calls that change the same variable at once: decide the order and
  refuse stale updates; two increments are still not atomic (document it).
- A value that cannot cross: say when it stops the call, at the call's line.
- The relay path (`engine.py`) rebuilds messages: forward and check the new
  fields there too, not only in `protocol.py`.
- The fifth test can pass while Omnic still holds the old value: add a check
  of Omnic's own record.

Codex's size estimate: A 12-16 files, 500-900 lines with tests and docs.

## Release push (started 15 Dec 2026)

Owner's words: build until a working product can go out to the world, with
Codex (gpt-6.3-astra) and Claude (Opus 5.5) working at the same time.

Done when: row 8 passes its tests; one real headerless website program runs
end to end as a developer would write it; `python dev.py test` and
`python dev.py release-check` pass. Publishing itself stays the owner's step.

Who does what, and why:

| Work | Who | Where | Why |
| --- | --- | --- | --- |
| Row 8, option A (plain variables during calls) | Codex | worktree `omnic-product-codex`, branch `codex/row8` | Hardest, most coupled change; Codex already reviewed the plan |
| Showcase website, run like a new user; each product bug becomes a failing test | Claude | `main`: `examples/`, `tests/test_showcase.py` only | Independent of row 8 files |
| Review and test the other's work before merge | both | - | Two models catch different mistakes |
| Row 3 call speed (JS->Py 1.89x, target 1.6x) | Codex, after row 8 | worktree, then merged | **Done 15 Dec: 1.30x / 1.42x (official run)** |

Rules: one writer per file; Codex never edits `main`, Claude never edits the
Codex worktree; merge only after the other's review and the full test run.
Option A was chosen under the owner's "build until working" go-ahead (his
open pick, recommended A); it is one revertable merge.
