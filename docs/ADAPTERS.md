# Language adapters

Everything Omnic knows about one language lives in one **adapter**. The core
(reading files, finding statement boundaries, choosing languages, running
blocks, validating shared data) never mentions Python or JavaScript. It talks
only to the classes in [`src/omnic/adapters/base.py`](../src/omnic/adapters/base.py).

Omnic ships five adapters: Python and JavaScript, which run in long-lived
processes; C, which is used only under its header and compiles each block into
its own program; and HTML and CSS, "content" languages that run in-process by
filling placeholders and adding their text to `shared`. This document describes the interface they implement and
what a future adapter must provide.

## What "supported" means

A language is supported only when all of this exists and is tested:

1. An adapter that implements the interface below.
2. Runtime or compiler discovery, with a clear message when it is missing or
   too old.
3. Syntax checks that report original line numbers.
4. Execution of blocks, with output passed on as it appears.
5. Shared data in and out, with unsupported values rejected by name.
6. Errors mapped to original `.poly` lines.
7. Time limits that actually stop the block.
8. Cleanup of every process and temporary file, on success, failure, timeout,
   and interruption.
9. Tests of all of the above, plus tests of data passing to and from the
   languages already supported.

Recognising a language's name, or highlighting it in the editor, is not
support.

Adapters are part of Omnic's own source in this release. There is no plugin
loading and no promise that an adapter can be installed without its runtime.
Whether third-party adapters can be loaded safely is a decision for later.

## The interface

### `LanguageAdapter`

| Member | Purpose |
| --- | --- |
| `name` | Canonical lower-case name, such as `"python"`. Used in headers, tags, and reports. |
| `aliases` | Other accepted names, such as `("py",)`. |
| `display_name` | Name shown to people. |
| `tag_marker` | Line-comment marker used for inline tags, such as `"#"`. `None` for languages whose blocks cannot carry a tag (HTML, CSS). |
| `starts_statement(line)` | Optional. Claim a line that looks like a comment (`#header {` is a CSS rule). Default: no. |
| `requirements` | One or two sentences on what must be installed and which versions. Shown by `omnic doctor` and the editor. |
| `persistent_state` | True when variables and functions from one block are still there in the next block of this language. |
| `needs_build` | True when blocks are compiled before they run. |
| `callable` | True when other languages can call this language's functions while the program runs, and it can call theirs. Python and JavaScript set it. The names of the callable languages reach an adapter as `WorkerContext.peers`. |
| `shares_names` | True when this language's top-level variables can cross to the other languages with this flag (`names.py`). Python and JavaScript set it. The worker must then honour `imports` and `exports` in its `run` request and return `names` and `unshared` in its result (below). Default False. |
| `detectable` | False when the language is used only under its own header. It is then never a candidate for unlabelled lines, has no inline tag, and a missing runtime affects only its own blocks. C sets this to False. |
| `find_runtime()` | Returns a `RuntimeStatus`: found or not, path, version, and if not usable a `problem` and a `hint`. |
| `analyze(code)` | Returns an `Analysis` of the text **without running it**. |
| `builtin_names()` | Names that always exist in this language (optional; default none). |
| `start_worker(context)` | Returns a `Worker` for one run. Called at most once per run, and only when the file has a block in this language. |
| `close()` | Releases helpers used by `analyze` (optional). |

### `Analysis`

`analyze` answers several questions at once, because one parse usually answers
them all.

| Field | Meaning | If unsure |
| --- | --- | --- |
| `syntax.ok` | The text is complete, valid code in this language. | |
| `syntax.incomplete` | The text is the start of valid code that more lines could finish. Used to find statement boundaries. | Say `False`. |
| `syntax.message`, `.line`, `.column` | The parser's complaint, with a 1-based line inside the given text. | |
| `syntax.relevant` | False when the text plainly was never meant as this language; the complaint is then left out of messages. | Say `True`. |
| `syntax.claimed` | True when the text was certainly meant as this language although it is not valid (it starts with an HTML tag); other languages' complaints are then left out. | Say `False`. |
| `empty` | Valid, and holds no code (only comments). | Say `False`. |
| `effect` | The statement's whole effect as JSON, when it is in the portable form below. | Leave it `None`. |
| `reads` | Top-level names the text needs to exist when it runs. Names used only inside function bodies do not count; they are needed later, if ever. | Leave the name out. A wrong entry can rule the language out by mistake. |
| `writes` | Top-level names the text may create. | Add the name. |
| `deferred_reads` | Names used inside function bodies and other code that runs later. They do not have to exist yet, but show which language uses a name. | Add the name. |
| `dynamic_scope` | The text can create names Omnic cannot see (star imports, `eval`, writing to a global object). Switches name evidence off for this language from here on. | Say `True`. |
| `evidence` | Local reasons to think the text is this language. `strong`: the text would fail in a language without this feature. `likely`: a clue about intent that is usually right. `hint`: style only. `likely` and `hint` are used only by the predictor. | Leave it out. |
| `failures` | Reasons the text would certainly fail in this language whatever the data, such as text + number in Python. The language is ruled out. | Leave it empty. |
| `fails_on_dict` | NAME, when the whole statement stores plain data in an attribute of NAME and would certainly fail in this language if NAME held a plain dictionary. The core uses it only when it can show NAME holds one. The stored value must call nothing. | Leave it `None`. |
| `notes` | Plain remarks on what the text means in this language when that can differ, such as "`//` is floor division". | |

**The portable effect form.** When every candidate language reports the same
`effect`, the choice of language cannot change the result, and Omnic does not
ask. Describe only statements you are sure about:

```text
statement:  {"set": KEY, "to": VALUE}           shared["KEY"] = VALUE
            {"assign": NAME, "to": VALUE}        NAME = VALUE
            {"store": NAME, "key": KEY,          NAME["KEY"] = VALUE
             "to": VALUE}
            {"call": "reverse", "on": TARGET}    TARGET.reverse()
TARGET:     {"read": KEY} or {"var": NAME}
VALUE:      {"int": 5}                           a whole number in the safe range
            {"float": 0.25}                      a number with a fractional part
            {"str": "text"}                      one-line text without escapes
            {"list": [VALUE, ...]}
            {"dict": [[KEY, VALUE], ...]}        quoted keys, in source order,
                                                 none made of digits
            {"read": KEY}                        shared["KEY"]
            {"var": NAME}                        a variable
```

The core, not the adapter, decides where a statement with variables runs: it
groups statements that share a variable and follows the other code that uses
it, using `reads`, `writes`, and `deferred_reads`. It also refuses names that
are built into any candidate language.

`store` means the same everywhere only for a dictionary, so the core accepts it
only when NAME was given a `dict` value earlier and every statement since is a
plain assignment, a shared entry, or a store into such a name. In a `store` or
a `dict`, report `None` for a KEY of digits only (JavaScript lists those first)
and for `__proto__`.

A whole-valued float such as `2.0` is left out, because it stays a float in
some languages and not in others. Anything that could differ between languages
(escapes, operators, calls, special keys such as `__proto__`) must give `None`.

An adapter describes only its own language. The core compares adapters'
answers; no adapter needs to know what another language does.

`reads`, `writes`, `evidence`, and `notes` are optional. An adapter that
returns only `syntax` still works: its statements are chosen by headers, tags,
and syntax alone.

### `Worker`

| Method | Contract |
| --- | --- |
| `run_block(request, timeout, emit)` | Run `request.code`. Return a `BlockResult` holding either the new shared data or a `BlockError`. Return within about `timeout` seconds; on a timeout, stop the block yourself and return an error of kind `timeout`. Pass program output to `emit(stream, text)` as it appears. Check `context.cancel` during long waits and return kind `interrupted` when it is set. Never raise for errors in user code. |
| `finish()` | Called once after the program's last block. Return True if the runtime may still have work to do and will report when it is idle; the default returns False. |
| `close()` | Stop the worker and release everything. Safe to call twice. May return a `BlockError` that surfaced after the last block. |

`BlockRequest` gives the worker `code`, the original `file` name, the original
`line` where the code starts, and a private copy of the shared data as `store`.

`BlockError` has a `kind` (`runtime`, `shared`, `exit`, `timeout`,
`interrupted`, `crash`, `protocol`), a `message`, the original-file `line` when
known, an optional `column`, and an optional call `trace`.

`WorkerContext` gives the adapter the program's `file`, a `cancel` event, and
`scratch_dir`: a directory that exists only for this run. **All build output
and temporary files must go there.** Omnic deletes it when the run ends,
however it ends.

### Shared data

The store a worker returns must contain only the portable types listed in the
[user guide](USER_GUIDE.md#shared-data). The coordinator validates it again
(`src/omnic/shared.py`) and rejects anything else, so an adapter cannot leak an
unsupported value to the next language. A good adapter checks first, in its own
language's words, and names the offending entry (`shared["items"][2]`).

Each adapter documents how the portable types appear in its language.

### Line numbers

Line 1 of `request.code` is line `request.line` of the original file. The
adapter must report errors in original-file lines. The Python adapter pads the
code with blank lines before compiling; the JavaScript adapter passes a line
offset to Node.

## Process workers

Both shipped adapters run blocks in a separate long-lived process and use the
helper class `ProcessWorker` (`src/omnic/procworker.py`), which handles
starting, the JSON-lines protocol, time limits, cancellation, crash reports,
and shutdown. The protocol is described at the top of
[`src/omnic/protocol.py`](../src/omnic/protocol.py).

All process workers of a run put their messages into one queue,
`WorkerContext.inbox`. A worker waiting for its block handles its own messages
and hands the rest to `WorkerContext.route`, which the engine provides. That is
how output from a JavaScript timer is shown, with its own label, while a Python
block runs. After the last block the engine sends `finish`; a worker answers
`drained` once nothing is left to do, and the run ends when all have.

**Calls.** A worker asks for a function in another language with a `call`
event naming the target language, the function, and the arguments. The engine
checks the arguments, passes the call to the target worker as a `call`
request, and returns that worker's `returned` event to the caller as a
`returned` request, checking the value. A callable worker must therefore be
able to receive `call` and `returned` requests while it is busy with a block:
the Python worker reads requests in a separate thread, and the JavaScript
worker relies on its event loop. For detection, each callable language's name
counts as a built-in name in the other callable languages.

For speed, `ProcessWorker`'s reader thread offers `call` and `returned` events
to `WorkerContext.relay`, which writes them to the other worker at once. That
write can block, so it is done only between two process workers of which at
least one passes `reads_while_writing=True`: its program keeps reading its input
even while stuck writing output (the Python worker has a thread that only
reads). Without that, and for anything going back to the sender, the message
goes through the inbox to the engine's main thread.

**The direct channel.** On Windows `WorkerContext.links` holds a pipe name and a
secret for the run, and calls and answers skip the engine altogether. The
Python worker listens (`ProcessWorker(link_role="listen")`) and says
`"link": true` when ready; the engine then sends the JavaScript worker
(`link_role="connect"`) a `link` request. Until the channel is connected, and on
other systems, calls go the way described above. Three things the engine did
become the workers' job:

- *Checking values.* The engine never sees them, so each worker must refuse
  exactly what `shared.py` refuses before sending (`tests/test_calls.py`,
  `CallValueChecks`).
- *Printed order.* Each message on the channel says how much output its sender
  has produced. The receiver notes this on its next event to the engine, which
  holds that event back until the output has arrived
  (`src/omnic/ordering.py`, `WorkerContext.order`, `ProcessWorker(name=...)`).
- *Calls nobody awaited.* A JavaScript `result` says how many calls it has sent
  directly; Python's next `run` says to start that many first
  (`WorkerContext.sent_directly`). They are started, not necessarily finished.

If a program stops, the other one fails the calls that were waiting for it. The
messages are listed at the top of `protocol.py`.

**Live handles.** A handle travels as `{"$omnic_handle": <number>, "owner":
<language>}`, exactly that, and `shared.py` checks the shape; a worker must
refuse a plain value that uses the key. A use of a handle is a `call` with two
more fields, `handle` and `use` (`get`, `set`, `call` or `value`), addressed to
the owner; `name` is the member, empty for the object itself. When a `get`
finds a method, the answer is `"callable": true` instead of a value, and the
caller calls it by name. The owner keeps its objects in a table, gives one
object one number, and turns handles that come back into the original object.
The Python worker queues functions and live-object operations together.
Its main thread serves them in arrival order between blocks and while
waiting for JavaScript. A timer rejects requests still queued after five
seconds. The main thread and timer claim each ticket under the same lock,
so an expired request cannot run later. Readers never execute user code.

**Reading requests on Windows.** A program that waits to read its standard
input stops other questions about that input on Windows, and loading numpy
asks one. `ProcessWorker(private_input=True)` gives the worker an empty
standard input and sends requests on a pipe of their own, named in
`OMNIC_INPUT_HANDLE`. The Python adapter uses it.

**Plain variables.** For a `shares_names` language, `run` carries `imports`
(values to set before the block), `exports` (all names that can cross, kept
for later calls), `versions` (the starting version of each known name, even
for a write without a read) and `replaced` (when each imported object was
last replaced). Its successful `result` carries `names` (changes since the
last report to Omnic, including changes received in calls) and `unshared` (exported
variables that exist but cannot cross, name to `{"type", "message"}`, where
`type` is `"function"` for a function). Only changed values are sent. The engine
validates every value like `shared` data.

A list or dictionary can be changed or replaced, and the other language must do
the same. `in_place` in a result lists the changed names whose object is the one
sent or received before; in a `run` request it lists the imports to apply by
updating the existing object. `same` is a list of groups of names that refer to
one object: reported for all exported names in a result, and in a request the
names to bind to the first of their group. A name that had a value and has none
now is reported in `unshared` with type `deleted` or `undefined`. A worker whose
language has more types than the shared data (Python's floats and tuples) keeps
them by comparing what arrives with what it holds. An `Analysis` also lists
`local_writes`, the part of `writes` bound by `def`, `class`, `function` or an
import: those can never cross, so unlike a plain variable they still show which
language a name belongs to.

On the direct channel and the relay, `call` and `returned` carry `names`,
`versions`, `replaced` and `same` when variables cross. Each worker records
separately what Omnic has and what its peer has confirmed in `versions`.
Only values newer than the recipient's copy travel. Apply them before
running the function or resuming the caller. A failure to copy a variable
fails the call at its source line. The relay checks the values again.

Each observed change advances that name one round. Python numbers round
`n` as `2*n`, JavaScript as `2*n+1`. The higher number wins even if the
messages arrive in reverse order. Apply a change in place only if the
receiver already holds at least the last replacement version. Python locks
the bookkeeping around these steps and releases it before running the
function, sending a message or waiting for an answer.

A block result also reports `versions`, `replaced` and `both` (names whose
current versions both workers hold). A caller outside a block reports
changes in a `names` event with the same fields, so a server need not wait
for another block. The engine checks both kinds of report and ignores old
versions. Programs without crossing names omit the call fields.

A new adapter may use `ProcessWorker` by supplying a worker program that speaks
that protocol, or implement `Worker` in any other way.

## Compiled languages

Nothing in the core assumes an interpreter or a process that stays alive. The
C adapter (`src/omnic/adapters/c_adapter.py`) is a working example. A
compiled-language adapter typically:

- set `needs_build = True` and, if each block is a separate program,
  `persistent_state = False`;
- in `analyze`, run the compiler in syntax-check mode, or a parser;
- in `run_block`, write the source to `context.scratch_dir`, compile it there,
  run the result with the shared data on its input, and read the new shared
  data from its output;
- map compiler and runtime errors back to original lines;
- count compile time against the time limit, or document that it does not;
- rely on `scratch_dir` removal for artifact cleanup, and stop any compiler or
  program still running in `close()`.

It must also say plainly what a block may contain (for example "complete
functions plus a `main`") and how the portable types look in that language.

The C adapter does exactly this: it checks blocks with `gcc -fsyntax-only`
during planning, writes each block's source and program into the scratch
directory, passes shared data as JSON on standard input, and reads it back from
a result file. Its C-side helper is `src/omnic/adapters/workers/omnic_shared.h`.
`#line` directives make gcc's messages and `__LINE__` refer to `.poly` lines.

The test suite also runs the core with a toy language, "Tally"
(`tests/tally_adapter.py`): in-process, no state between blocks, and a build
step. Tally is a test fixture, not a supported language.

## Checklist for adding a language

1. Write the adapter and, if needed, its worker program.
2. Add it to `default_registry()` in `src/omnic/adapters/__init__.py`.
3. Add tests modelled on `tests/test_adapters.py`: runtime found and missing,
   syntax answers (complete, incomplete, wrong), state between blocks, every
   shared type in and out, unsupported values, original error lines including
   functions from earlier blocks, output streams, timeout, cancellation, and
   shutdown.
4. Add tests of data passing between the new language and each existing one.
5. If the language compiles, test that artifacts are gone after success and
   after failure.
6. Add the language to the editor grammar (`studio/syntaxes`) if it should be
   highlighted under its header. The editor needs no other change: it reads
   language names, headers, and tags from `omnic doctor`.
7. Update the README, the user guide, and the changelog. Only then call the
   language supported.
