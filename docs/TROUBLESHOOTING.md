# Troubleshooting

Start with `omnic doctor`. It checks the runtimes and prints what to do about
anything missing.

## Installing and starting

### `omnic` is not recognised as a command

pip installed the command into a folder that is not on PATH. Either:

- after the [source Quickstart](QUICKSTART.md), use
  `& .\.venv\Scripts\python.exe -m omnic doctor` from the checkout, or
- activate the virtual environment where Omnic is installed and use
  `omnic doctor` or `python -m omnic doctor`, or
- add that interpreter's `Scripts` folder to PATH. Run
  `python -m pip show -f omnic` with the same interpreter you installed into
  to locate the files.

### `omnic doctor` says JavaScript is missing

```text
[missing] JavaScript: Node.js was not found on PATH.
```

Install Node.js 20 or newer from <https://nodejs.org>, then open a **new**
terminal so it sees the changed PATH. If Node is installed somewhere unusual,
set `OMNIC_NODE` to the full path of `node.exe`.

While Node is missing, files that use only `[python]` headers still run. Lines
without a header cannot be checked, because detection needs every runtime.

### `omnic doctor` says C is missing

C blocks need gcc. On Windows, install MinGW-w64, make sure `gcc --version`
works in a new terminal, or set `OMNIC_CC` to the full path of `gcc.exe`.
Files without `[c]` blocks are not affected.

### `TypeScript requires Node.js with built-in type stripping enabled`

JavaScript-only verification works with Node.js 20+. To verify TypeScript
files directly or run the full verifier self-test, install Node.js 24.x or
a current Node.js 22 release with native type stripping enabled. Alternatively,
compile TypeScript to JavaScript before verifying.

### `Node.js 18.x is too old`

Omnic needs Node.js 20 or newer. Install a newer version.

### `OMNIC_PYTHON points to ..., which could not be run as Python`

The variable must hold the full path of a `python.exe` of version 3.10 or
newer. Fix the path, or remove the variable to use the Python that runs Omnic.

## Before the program runs

### `Line N could be Python or JavaScript, and Omnic will not guess`

The statement is valid in both languages and nothing rules one out. Add a tag
at the end of the line (`# py` or `// js`) or put a header above it. The lines
under the message say what Omnic found, including any difference in meaning.

Run `omnic inspect FILE` to see every statement and the reasons.

### `the names it uses point to different languages`

The statement uses one name that exists only in Python and another that exists
only in JavaScript, for example `print(local)` where `local` was defined with
`const`. It cannot work in either language as written. Ordinary variables do
not cross between languages; pass the value through `shared`:

```text
const local = 7;
shared.local = local;
print(shared["local"])
```

### `The statement starting on line N is not valid Python or JavaScript`

No language accepts the text. Both parsers' messages are listed below it. Look
for a typo on the line they point to. If the statement spans several lines, an
unclosed bracket or quote on the first line is the usual cause; in that case
the statement may be reported as running to the end of the region.

### `<div> opened on line N is never closed; add </div>`

An HTML block ends when every tag it opened is closed. A missing end tag makes
the HTML run on into the code below it. Add the end tag.

### `The placeholder {{ name }} cannot be filled`

`shared["name"]` does not exist when that HTML or CSS block runs. Set it in an
earlier block. To show `{{ name }}` literally, for example for a browser
template library, write `\{{ name }}`.

### `Python syntax error: ...` or `JavaScript syntax error: ...`

The error is in a block under a header. The line number is the line in your
`.poly` file.

### `[name] is not a language Omnic supports`

A line holding only `[name]` is always a header. Supported headers are
`[python]`, `[py]`, `[javascript]`, `[js]`, `[node]`, and `[auto]`.

### `The statement on line N is tagged as Python but is not valid Python`

The tag and the code disagree. Fix whichever is wrong.

### A line was detected as the wrong language

Detection is experimental. Label the line with a tag or header; that always
wins. If you can, keep the file: it is a useful test case.

One surprise worth knowing: some text is valid in a language you did not
expect. `this is not code` is valid Python (`is not` is an operator).

## While the program runs

### `NameError: name 'x' is not defined` / `ReferenceError: x is not defined`

A variable that both languages mention crosses on its own, so this usually means
the variable was never created before the block that reads it, or it is a
function, module or other value that cannot cross (Omnic then stops at the line
that needs it and says so). Call a function in the other language with
`await python.name(...)` or `javascript.name(...)`, or put plain data in
`shared`.

### `python.name cannot be called yet: no Python code has run in this program`

A call needs the other language to be running. Make sure a block in that
language comes before the call, usually the one that defines the function.

### `Python has no function named ...` / `JavaScript has no function named ...`

The function must be defined at the top level of the other language, in a
block that has already run. Check the spelling.

### My JavaScript got `[object Promise]` from `python.something(...)`

Calls from JavaScript return a promise. Put `await` in front:
`const value = await python.something(...)`.

### `shared["x"] is a set, which cannot be shared`

Only JSON-like values can cross: text, numbers, booleans, `None`/`null`, lists,
and dictionaries with text keys. Convert first, for example
`shared["x"] = sorted(my_set)`. Local variables are not restricted.

### `shared["n"] is ..., which is outside the whole-number range`

JavaScript cannot represent whole numbers beyond `2**53 - 1` exactly, so Omnic
refuses to send them. Share the number as text and convert it back.

### A number came back as `5` instead of `5.0`, or the other way round

JavaScript has one kind of number. Python keeps a float where it already had
one, but a new name or entry created in JavaScript, or a call's result, arrives
as an `int` when it is whole: use `float(...)`. A value that was a float stays
one even if JavaScript rounded it: use `int(...)`. The full rules are in the
user guide under "What keeps its type".

### `Identifier 'x' has already been declared`

Two JavaScript blocks declare the same name with `let` or `const`. All
JavaScript blocks share one scope. Declare the name once and assign to it
afterwards. Node reports this for the block as a whole, so the line shown is
the block's first line.

### `The block ran longer than the 30 second limit and was stopped`

Each block has a time limit. Raise it with `--timeout 120`, or split the work.
If the block is meant to run for ever, such as a Python `serve_forever()`, use
`--timeout 0` (in VS Code: set **Omnic: Run: Timeout Seconds** to 0).

### The program does not end

Something is still running: a JavaScript server or timer, or a Python thread.
Omnic says so after a second. Press `Ctrl+C` to stop it. If you did not mean
to leave anything running, look for `setInterval`, `listen(...)`, or a thread
that never finishes.

### `C syntax error: 'x' undeclared`

C blocks do not share variables: each one is a separate program. Put the value
in `shared` in the earlier block (`shared_set_int("x", x);`) and read it in the
later one (`int x = shared_int("x");`).

### `shared["n"] is text, not a number` (in a C block)

The C function must match the entry's type: `shared_int` or `shared_num` for
numbers, `shared_str` for text, `shared_bool` for booleans. Check what the
earlier block stored.

### `The C program crashed: an access violation`

The C code used a bad pointer or array index. The line shown is where it
happened. If the message says the exact line is not known, the crash was
inside a C library function: look at the library calls in the block, for
example a `NULL` passed to `strlen` or `printf("%s", ...)`.

### `C build failed: undefined reference to ...`

The block calls a function that exists nowhere. Define it inside the block or
link the library it comes from (only the C standard library and the maths
library are linked).

### `Interactive input is not available inside Omnic blocks`

`input()` cannot be used. Read from a file, or put the values in the program.

### A later block ran before my JavaScript promise finished

A block does not wait for work it merely starts. Put `await` in front of the
promise so the block waits for it: `const data = await load();`.

### `The JavaScript worker stopped unexpectedly`

The worker process died, usually because native code crashed or the process
was killed from outside. The last output from the worker is shown under the
message.

### My program started another program and it is still running

Omnic stops the workers it started. It does not stop programs your own code
started.

## Omnic Studio (VS Code)

### "Omnic could not start"

The extension brings its own runner but needs Python 3.10 or newer to start
it. Install Python from <https://www.python.org> and restart VS Code, or open
**Settings**, search for **Omnic: Python**, and enter the full path of a
`python.exe`. **Omnic: Open Setup Guide** has the full steps.

### I want the output in the panel, not the terminal

Set **Omnic: Run: Show In** (`omnic.run.showIn`) to `output`.

### Clicking ▶ says "Code language not supported or defined"

That is the Code Runner extension's button, not Omnic's. Code Runner does not
know `.poly` files. Use the ▶ whose tooltip says **Omnic: Run Program**, or
press `Ctrl+Alt+R`.

### My Python blocks cannot import a package

Python blocks run in the Python that starts Omnic. Set **Omnic: Python** to the
`python.exe` of the environment where the package is installed.

### "understands omnic.inspect/1, but the installed omnic command speaks ..."

This only happens when **Omnic: Command** points at an `omnic` you installed
yourself from a different release. Clear the setting to use the runner that
comes with the extension, or install matching versions.

### Nothing is marked in the editor

Check the language mode in the status bar says **Omnic Poly**. Check
`omnic.inspect.trigger` is not `manual`. Run **Omnic: Inspect Language
Choices** and look at the **Omnic** output panel.

### The Run command does nothing in a new folder

VS Code opened the folder in Restricted Mode. Omnic does not run programs in an
untrusted workspace. Trust the folder if you trust its files.

### Colours under headers look different from colours elsewhere

Under a header the real Python or JavaScript highlighting is used. Elsewhere a
grammar cannot know the language, so simpler shared rules apply. The label and
margin bar always show the language Omnic chose.
