# User guide

How to write and run `.poly` programs with Omnic 0.1.

- [The shape of a program](#the-shape-of-a-program)
- [Choosing languages](#choosing-languages)
- [Shared data](#shared-data)
- [What each language can do](#what-each-language-can-do)
- [Running](#running)
- [Inspecting](#inspecting)
- [Strict and permissive mode](#strict-and-permissive-mode)
- [Errors and stopping](#errors-and-stopping)
- [Settings through the environment](#settings-through-the-environment)
- [Limits](#limits)

## The shape of a program

A `.poly` file is UTF-8 text. It is read from top to bottom as a list of
**statements**, each in one language. Consecutive statements in the same
language form a **block**, and each block is sent to that language's worker to
run.

A statement is always complete in one language. A loop, a function, or an
`if` with its `else` cannot start in one language and end in another, and two
languages cannot share a line.

Supported languages are Python, JavaScript (Node.js), HTML, CSS, and C (gcc). C
is used only under a `[c]` header.

## Choosing languages

### Headers

A line that holds only a language name in square brackets is a header:

```text
[python]
...everything here is Python...
[javascript]
...everything here is JavaScript...
```

| Header | Language |
| --- | --- |
| `[python]`, `[py]` | Python |
| `[javascript]`, `[js]`, `[node]` | JavaScript |
| `[c]` | C |
| `[html]`, `[htm]` | HTML |
| `[css]` | CSS |
| `[auto]` | Switch back to detection |

Header names are not case-sensitive. A header's region is always exactly one
block, even when the header before it names the same language.

A line holding only `[name]` is always read as a header. `[ruby]` is an error,
not Python code. If you really mean a one-item list as a statement, write it
differently, for example `value = [name]`.

Under a header nothing is treated as a tag. `x = 9 // py` under `[python]` is
ordinary Python: nine floor-divided by a variable named `py`.

### Tags

Outside headers, a statement can carry a tag at the end of one of its lines:

```text
total = 7 // 2      # py
label = "7" + 2     // js
```

A tag is a comment marker (`#` or `//`) followed by a Python or JavaScript name
or alias and nothing else. C has no tag: use a `[c]` header, so a Python line
such as `x = 7 // c` stays ordinary code. Either marker works with either language. The tag is removed
before the statement runs. Text that looks like a tag inside a string is left
alone. A line that holds only a tag is an ordinary comment.

A tag covers its whole statement, so on a multi-line statement it can go on any
line; the last line is the usual place. Two different tags in one statement are
an error. A tagged statement must be valid in the tagged language.

### Detection

Untagged statements outside headers are decided in this order:

1. **Syntax.** If only one language accepts the text, that is the language.
   `const x = 1;` is not valid Python; `def f():` is not valid JavaScript.
2. **Names.** If the statement reads a name that exists in only one runtime,
   it can only work there. This covers built-in names (`print` and `len` exist
   only in Python; `console`, `Math`, and `true` only in JavaScript) and
   variables that earlier statements defined. It also works backwards: when a
   Python statement uses `radius`, and exactly one earlier statement could
   have defined `radius`, that statement must be Python too.
3. **Patterns.** A method or access form only one language has: `.push(...)`,
   `.length`, `.toUpperCase()`, and `shared.name` point to JavaScript;
   `.append(...)`, `.upper()`, and `shared.get(...)` point to Python.

4. **Same effect.** A statement that does exactly the same thing in both
   languages needs no choice of its own. Omnic recognises a small safe form:
   - setting a shared entry to a plain value: `shared["limit"] = 10`;
   - setting a variable to a plain value: `mode = "fast"`, `size = width`;
   - setting an entry of a dictionary: `user["city"] = "Pune"`, but only when
     Omnic can show that `user` holds a dictionary there (see below), and not
     for a key made of digits, which JavaScript would move to the front;
   - reversing a list: `shared["steps"].reverse()`, `items.reverse()`.

   Plain values are whole numbers, fractional numbers such as `0.25`, one-line
   text without `\` escapes, lists, records with quoted keys (none made of
   digits only), other
   `shared["key"]` entries, and variables.

   A statement that only touches `shared` joins the code next to it. A
   statement that sets or uses a variable has to run where that variable is
   used, so all such statements that share the variable are placed together,
   in the language of the other code that uses it, including code inside
   function bodies. Omnic still asks when that other code is undecided, when
   both languages use the variable, when nothing creates a variable that is
   read, when the name is a built-in such as `print` or `console`, or when the
   file uses `eval`, `exec`, or star imports. Inspection shows "same in every
   language".

The first three are evidence that the statement would *fail* in the other
language; the fourth shows that the choice makes no difference. Style clues
such as a trailing semicolon are shown as hints and never decide.

Anything outside that safe form is not treated as the same, even when it looks
harmless: `shared["x"] = 2.0` stays a float in Python but becomes a whole
number in JavaScript, and `shared["x"] = 7 // 2` means 3 in Python and 7 in
JavaScript.

5. **Certain failure.** A statement that would always fail in one language is
   not that language: `shared["label"] = "Total: " + 5` raises TypeError in
   Python, so it is JavaScript. Only parts that always run count; code inside
   functions, `if ... else` expressions, `and`/`or`, and comprehensions is
   skipped.

   Python also cannot give a dictionary an attribute, so after
   `user = {"name": "Asha"}` the line `user.age = 30` is JavaScript, and sets
   the entry `user["age"]`. Omnic claims this only when it can show what `user`
   holds: it was given a dictionary written out in the file, and every line
   since is a plain assignment or stores into such a dictionary. A call, a
   loop, or anything else in between could have given the name another object,
   and then this rule says nothing.
6. **Prediction.** For a statement still open, Omnic predicts the language
   from the code around it and clues inside it:
   - the nearest firmly decided statement before it and after it (3 each);
   - clues that are usually right, such as `// 2` dividing by a number, which
     would be an odd JavaScript comment (2);
   - style hints such as a trailing semicolon, camelCase, or snake_case (1).

   It decides when one language has at least 4 and leads by at least 3.
   Predicted statements never count as support for other predictions. Each
   prediction is reported: as one note on standard error when you run, as
   `method: "predicted"` in inspection, and as a blue mark in the editor. A
   tag or header always overrides it. `--no-predict` (or the editor setting
   **Omnic: Predict**) turns it off.

When the evidence runs out, the statement is **unresolved**. Typical cases:

- `value = 7 // 2` with Python before it and JavaScript after it.
- The evidence conflicts: `print(local)` where `local` was defined in
  JavaScript.
- A plain variable used by both languages.

Omnic then reports the line and asks for a tag or header. See
[strict and permissive mode](#strict-and-permissive-mode).

**What prediction can get wrong.** Prediction follows the code around a line,
which is usually what you meant, but not always: a JavaScript line written in
the middle of Python code, valid in both and with no clue of its own, is
predicted as Python. Its meaning can then differ silently, for example `7 // 2`
giving 3 instead of 7. Look at the note after a run, or the blue marks in the
editor, and add a tag where a prediction is wrong.

Detection is experimental. It follows names only at the top level of the file,
does not understand every library, and switches name evidence off for a
language once that language uses features that create names invisibly (Python
star imports, `exec`, `eval`, `globals()`; JavaScript `eval`, `globalThis`,
top-level `this`). When the choice matters, use a header or a tag.

### Comments

Outside headers, a line that holds only a comment in either style (`# ...` or
`// ...`) is skipped, so you can comment a mixed file freely. A `/* ... */`
comment on its own lines is skipped too. A comment after code on the same line
belongs to that statement and must suit its language.

## Plain variables

A top-level variable that both Python and JavaScript mention is one variable
for the whole file. You need no `shared`, and under detection no header:

```text
total = 0
for n in [1, 2, 3]:
    total += n

const doubled = total * 2;
console.log(doubled);
```

How it works:

- Omnic reads which variables each block needs and which it sets (from each
  language's own parser; nothing runs). A name that only one language mentions
  stays in that language and is never copied.
- Just before a block runs, the newest value of each variable it needs is set
  in its language. Just after, the variables it changed are sent back. Inside a
  block the variable is a normal variable, so using it costs nothing extra.
- The last write wins. If both languages assign `x`, the language that runs
  later decides what the next block sees.
- Changing a list or dictionary in place (`items.push(3)`, `items.append(3)`,
  `items[0] += 1`) counts as a change.
- Values follow the rules under "What can be shared" and "What keeps its type"
  below.
- Names a language already has are never replaced: a Python variable called
  `URL` does not change JavaScript's `URL`, and `print`, `console` and
  `shared` are reserved.
- A JavaScript `const` cannot be given a new value by Python. Omnic stops at
  the block that needs it and tells you to use `let`.
- A function, class, module, connection, set or other value that cannot cross
  stops the program at the line that needs it, with the reason. For a
  function the message points to `await python.name(...)` or
  `javascript.name(...)`.
- Changing and replacing are different, as in one language. After
  `backup = items` in Python, JavaScript's `items.push(3)` shows in `backup`
  too, while `items = items.concat([3])` leaves `backup` as it was. Two names
  for one list that both cross stay one list. So a `const` list or object can
  be changed from Python, though not replaced.
- A copy is made at each hand-over, not a live link. A second name for
  something *inside* a list or dictionary (`first = rows[0]`) may keep the old
  contents after the other language changes it; read `rows[0]` again.
- A name that loses its value, through `del` in Python or `delete` or
  `undefined` in JavaScript, is not left with its old value on the other side:
  a block that uses it stops and says what happened.
- A call between Python and JavaScript takes the caller's changes with it.
  The function sees them when it starts. Its changes reach the caller before
  Python returns or JavaScript resumes after `await`. This also works for
  nested calls and callbacks after the last block. Explicit `shared` data
  still moves at block boundaries.
- Each side checks all plain variables that both languages mention, even
  those the function does not read. A value that cannot cross stops the call
  at the caller's line. Large lists take time to check even when unchanged.
- A JavaScript block can see changes while it awaits a promise. A Python
  block can see changes while it waits for JavaScript, when Python can
  answer callbacks. Otherwise incoming calls wait for the block to end.
  A late answer cannot replace a newer version. If both sides write from
  the same version before seeing each other's change, JavaScript wins the
  tie. Two increments are **not atomic**. To count every request, do the
  whole increment in one function, using a lock if Python threads can overlap.
- Plain variables are on by default and cannot be switched off; they only act
  on names both languages mention. A program that uses only `shared` behaves
  as before.

Detection uses the same idea: a variable that one language defines does not
prove that a line which reads it is that language. Built-in names (`print`,
`console`) and names bound by `def`, `class`, `function` or an import still do.
A line that is valid in both languages and might mean something different (for
example `balance += 50;`) is still refused with a request for a tag.

## Shared data

Each block receives a copy of the current shared data in a variable named
`shared`:

| | Python | JavaScript |
| --- | --- | --- |
| Type | `dict` | plain object |
| Read | `shared["name"]` | `shared.name` or `shared["name"]` |
| Write | `shared["name"] = value` | `shared.name = value;` |
| Delete | `del shared["name"]` | `delete shared.name;` |

When a block finishes without an error, Omnic checks its `shared` and passes it
to the next block. If the block fails, its changes to `shared` are discarded.

### What can be shared

| Value | Python | JavaScript |
| --- | --- | --- |
| Text | `str` | string |
| True / false | `bool` | boolean |
| No value | `None` | `null` |
| Number | `int`, `float` | number |
| List | `list` (a `tuple` is accepted and arrives elsewhere as a list) | array |
| Record | `dict` with text keys | plain object |

Rules:

- Numbers must be finite. Whole numbers must lie between `-(2**53 - 1)` and
  `2**53 - 1`, the range JavaScript can represent exactly. This applies to
  whole-valued floats too.
- A line such as `big = 9007199254740993` is valid in both languages. When
  Omnic places it in JavaScript (for example because the code around it is
  JavaScript), it runs as JavaScript, which stores 9007199254740992, and
  Omnic prints a warning naming both values before the program starts. Write
  `9007199254740993n` for an exact BigInt, or tag the line `# py`.
- JavaScript has one kind of number, so Python's `5.0` arrives there as `5`.
  See "What keeps its type" for what Python gets back.
- Dictionary keys must be text. A Python `{1: "one"}` is rejected rather than
  silently turned into `{"1": "one"}`.
- A missing entry is different from an entry holding `None`/`null`.
- Nesting is limited to 64 levels and the total size to 16 MiB as JSON.

Rejected, with a message naming the entry such as `shared["bad"]`: sets,
bytes, functions, class instances, modules, `undefined`, `NaN`, infinity,
`BigInt`, `Date`, `Map`, `Set`, arrays with holes, getters and hidden
properties, and data that contains itself.

### What keeps its type

JavaScript has fewer types than Python. When a value comes back, Python compares
it with the value it already holds:

| Python had | The other language did | Python gets |
| --- | --- | --- |
| float `3.0` | nothing | float `3.0` |
| float `3.0` | added 1 | float `4.0` |
| a list of only floats | changed or added whole numbers | floats |
| int `1` | divided by 2 | float `0.5` |
| a tuple | nothing | the tuple |
| a tuple | changed it | a list |
| a dictionary | changed some entries | the same key order |

What cannot be remembered:

- A float stays a float even when the other language rounds it on purpose
  (`Math.floor`) or stores a count in it. Python's `range()` and slicing refuse
  a float, so wrap such a value in `int()`.
- This includes C: `shared_set_int` into an entry that Python held as a float
  gives Python a float.
- A new name or entry created in JavaScript has no earlier type, so a whole
  number arrives in Python as an `int`.
- In a list that mixes `int` and `float`, a float that JavaScript moves or
  changes to a whole number arrives as an `int`.
- Arguments and results of calls between languages are copies with no earlier
  value: `javascript.same(3.0)` returns `3`.
- JavaScript's `-0` arrives in Python as `0` when it is a new value.

Anything with no exact partner is refused rather than converted: `NaN`,
infinity, large whole numbers, `BigInt`, `bytes`, dates, sets and `Map`.

Values are copied, not linked. If you keep a reference to a list from `shared`
in a local variable, that variable still holds the old copy after another
language changes the entry. Read `shared` again instead.

Local variables may hold anything. The rules apply only to what is in `shared`
when a block ends, and to a plain variable that both languages mention.

You may assign a new dictionary or object to `shared` (`shared = {...}`). In
JavaScript you may not declare it again with `let shared` or `const shared`.

## What each language can do

### Python

- Blocks run in one Python process that lasts for the whole run. Variables,
  imports, functions, and classes from one Python block are available in the
  next.
- By default it is the same Python that runs Omnic, so the packages installed
  there are available. To use another Python, see
  [settings](#settings-through-the-environment).
- The program's folder is on the import path, so `import helper` finds
  `helper.py` next to the `.poly` file.
- `print` and writes to `sys.stdout`/`sys.stderr` are captured and shown as
  they happen, including from threads.
- Threads a block starts keep running after the block. The program stays
  alive while a normal (non-daemon) thread is running, as in any Python
  program.
- `input()` is not available: standard input belongs to Omnic.
- Calling `exit()` or `sys.exit()` stops the whole program and counts as a
  failure.

### JavaScript

- Blocks run in one Node.js process that lasts for the whole run, in Node's
  global scope. Top-level `let`, `const`, `var`, functions, and classes from
  one block are available in the next.
- Use `require(...)`; `import` statements are not supported. `require`
  resolves modules relative to the program's folder, so packages installed
  with npm next to your `.poly` file are found.
- A block may use `await` at the top level. The block ends when the awaited
  work does, and what it declared (`const`, `let`, functions, classes) is
  still there in later blocks.
- Work a block starts without waiting for it, such as a server, a timer, or a
  promise, keeps going after the block. If it throws an error, the program
  stops with that error. See
  [programs that keep running](#programs-that-keep-running).
- `console.log` and friends, and `process.stdout.write`, are captured and shown
  as they happen.
- Declaring the same `let` or `const` name in two blocks is an error, as it is
  in one Node script. Node reports that error for the block as a whole, so the
  line shown is the block's first line.
- Calling `process.exit()` stops the whole program and counts as a failure.

### HTML and CSS

HTML and CSS are *content*: nothing outside Omnic runs them. They are found
without headers and have no inline tags.

**Where a block starts and ends.** HTML starts at a line that begins with a
tag and continues until every tag it opened is closed. So close your tags:
`<p>` needs `</p>` (list items, table cells, and a few others may be left
open, as HTML allows, when an enclosing tag closes them). Tags that never
have an end, such as `<br>`, `<img>`, and `<meta>`, are fine. CSS is a run of
rules such as `body { margin: 0; }`, including `@media` and `@keyframes`. A
CSS rule may start with `#id {`; a `#` line that is not a CSS rule is a
comment, as before.

**What running one does.**

1. Placeholders are filled from `shared`:

   | You write | You get |
   | --- | --- |
   | `{{ title }}` | `shared["title"]`, with `<`, `>`, `&`, and quotes made safe for HTML |
   | `{{ user.name }}`, `{{ items.0 }}` | a nested entry or list item |
   | `{{{ rows }}}` | the value exactly as it is, for HTML you built yourself |
   | `{{{ data }}}` with a list or record | JSON, ready for `<script>const data = {{{ data }}};</script>` |
   | `\{{ kept }}` | the text `{{ kept }}`, untouched |

   Numbers and text are inserted as they are, `True` as `true`, and an empty
   value as nothing. In CSS nothing is escaped. A placeholder whose entry does
   not exist stops the program and names the line.
2. The result is added to `shared["html"]` (or `shared["css"]`), on a new line
   after what earlier blocks of that kind added. All HTML in a file therefore
   forms one page, in file order, and code between the pieces can set the
   values that later pieces use.

Later blocks use `shared["html"]` and `shared["css"]` like any other shared
text, typically to serve them. JavaScript for the browser goes inside
`<script>` in the HTML; a JavaScript block of its own runs in Node.js.

Limits: one page per file (build others in code); no loops or conditions in
placeholders (build the text in code and insert it with `{{{ }}}`); a lone
backtick in HTML text can confuse tag detection on later lines.

### C

C blocks need gcc. On Windows, MinGW-w64 works; `omnic doctor` shows whether
it was found. Set `OMNIC_CC` to the full path of `gcc.exe` if it is not on
PATH. Without gcc, Python and JavaScript work as usual and only `[c]` blocks
cannot run.

How a C block is built:

- The block is the body of `main()`. Write statements, as you would inside a
  function. `#include` lines may appear anywhere in the block; Omnic moves
  them to the top.
- Each C block is compiled into its own program and runs once. Variables do
  not carry over to the next C block. Pass values through `shared`.
- Functions can be defined inside the block. This uses a gcc extension
  (nested functions).
- Every C block is checked by gcc before anything runs. A C error stops the
  whole program up front, with its line in the `.poly` file.
- Compiling counts toward the block's time limit.
- `printf` output appears as it happens. Reading standard input is not
  possible.
- Calling `exit(0)` ends the block normally; any other exit status, or a crash,
  stops the program.

Shared data in C uses these functions. `key` is a string such as `"total"`:

| Read | Returns |
| --- | --- |
| `shared_has(key)` | 1 if the entry exists, else 0 |
| `shared_is_null(key)` | 1 if the entry is `None`/`null` |
| `shared_int(key)` | `long long`; the entry must be a whole number |
| `shared_num(key)` | `double` |
| `shared_bool(key)` | `int`, 0 or 1 |
| `shared_str(key)` | `const char *`, UTF-8 text |
| `shared_len(key)` | `size_t`, the length of a list |
| `shared_int_at(key, i)`, `shared_num_at(key, i)`, `shared_str_at(key, i)`, `shared_bool_at(key, i)` | item `i` of a list |

| Write | Effect |
| --- | --- |
| `shared_set_int(key, v)`, `shared_set_num(key, v)`, `shared_set_bool(key, v)`, `shared_set_str(key, text)`, `shared_set_null(key)` | sets an entry |
| `shared_set_int_list(key, array, n)`, `shared_set_num_list(key, array, n)`, `shared_set_str_list(key, array, n)` | sets an entry to a list |
| `shared_delete(key)` | removes an entry |

**Nested records and lists** are reached with a path: `/` then each record key
or list position, separated by `/`, for example `"/config/sizes/2"`. Inside a
key, write `~1` for a `/` and `~0` for a `~`.

| Path function | Effect |
| --- | --- |
| `shared_path_int(path)`, `shared_path_num`, `shared_path_bool`, `shared_path_str` | read a value |
| `shared_path_has(path)`, `shared_path_is_null(path)` | 1 or 0 |
| `shared_path_len(path)` | items in a list, or keys in a record |
| `shared_path_key(path, i)` | the name of key `i` of a record, in order |
| `shared_path_set_int(path, v)`, `shared_path_set_num`, `shared_path_set_bool`, `shared_path_set_str`, `shared_path_set_null(path)` | set a value |
| `shared_path_new_record(path)`, `shared_path_new_list(path)` | create an empty record or list there |
| `shared_path_delete(path)` | remove a key or a list item |

When setting, the record or list the value goes into must already exist. In a
list, the position must be an existing item, or the next one to add an item.

A missing entry, a wrong type, an item past the end of a list, text that is not
valid UTF-8, or a number that cannot be shared stops the program with a message
naming the place, such as `shared["config"]["sizes"][5]`, and the line. Entries
a block does not touch are passed on exactly as they arrived. Text returned by
`shared_str` or `shared_path_str` stays valid until that value is changed.

**Crashes.** If a C block crashes, for example through a bad pointer, Omnic
names the line where it happened, and the function if it was not the block
itself. When the crash happens inside a C library function, such as `strlen`
given a null pointer, the exact line is not known and the block's first line
is shown. Exact crash lines need gcc's `addr2line` tool, which comes with
MinGW-w64, and 64-bit Windows.

### Working directory

Relative file paths in your code are relative to the folder where you ran
`omnic`. Omnic Studio runs programs from the folder that holds the file.

## Running

```powershell
omnic run program.poly
```

Output is shown as it is produced, each line prefixed with its language.
Standard error from your code goes to standard error, with the same prefix.
`--no-labels` removes the prefixes.

Each block has a time limit, 30 seconds by default. Change it with
`--timeout SECONDS`; `--timeout 0` means no limit. `Ctrl+C` stops the run.

### Calling functions across languages

`shared` carries data forward from one block to the next. A call fetches an
answer right now, from a function in another language:

| In | You write | What happens |
| --- | --- | --- |
| JavaScript | `const n = await python.total([1, 2]);` | Python's function `total` runs with a copy of the arguments; its result comes back. The call returns a promise, so use `await`. |
| Python | `text = javascript.label(6.5)` | JavaScript's function `label` runs; if it is `async` or returns a promise, Python waits for it. The call returns the value. |

Rules:

- The function must exist at the top level of the other language: a Python
  `def`, or a JavaScript function, including `const name = (x) => ...`.
- The other language must already have run some code in this program.
- Arguments and results are copied and follow the rules for
  [shared data](#shared-data). A JavaScript function that returns nothing
  gives Python `None`.
- An error in the called function arrives as an error in the caller, with the
  function's name and line: `python.risky failed (line 2): ZeroDivisionError`.
  In Python you can catch it with `except Exception`; in JavaScript with
  `try`/`catch` around the `await`.
- Calls work inside blocks and after the last block, for example in a web
  server's request handler. That is how a page gets fresh data for every
  visitor.
- `shared` is not updated by a call. Pass what the function needs as
  arguments and take what it produces from its result.
- Python runs calls in arrival order, one at a time, on the thread that ran
  the blocks. A function can use a SQLite connection made in a block.
  A slow Python function holds up other Python calls, even if JavaScript
  starts them together with `Promise.all`.
- A call waits for the running Python block to end. While Python itself
  waits for JavaScript, it can answer incoming calls on that same thread.
  This lets JavaScript call back into Python before returning its answer.
- A call fails, and will never run later, only when the Python code ahead of
  it (a block, or another call) has been running for **30 seconds** without
  waiting for the other language. The error names that block (file and line)
  or that function. A queue of short calls never makes a call give up: each
  waits its turn, as in plain Python. The limit also applies with
  `--timeout 0`; set `OMNIC_CALL_WAIT_SECONDS` to change it. It does
  not stop a function that has already started. If Python needs to serve
  calls while a server runs, start the server in a separate thread so the
  block can end.
- Known limit: Python runs one call at a time, like plain Python. If a
  Python function `outer` calls JavaScript, and JavaScript then calls a
  Python function `inner` that waits for `outer` to finish, neither can go on
  (plain single-threaded Python would be stuck the same way). Omnic cannot
  break this wait for you, because both calls have already started.
- A call that JavaScript does not `await` has started by the time the next
  Python block runs, but it may not have finished. `await` it if the next
  block needs its effect.
- C functions cannot be called, and C cannot call out.

The names `python` (in JavaScript) and `javascript` (in Python) are reserved
for this.

### Live objects

A call or `shared` gives the other language a copy. `live(x)` gives it the
object `x` itself, which stays in its own language:

| In the other language | JavaScript writes | Python writes |
| --- | --- | --- |
| Read a member | `await h.total` | `h.total` |
| Change a member | `h.total = 5;` | `h.total = 5` |
| Call a method | `await h.add(2)` | `h.add(2)` |
| Call it (a function) | `await h(2)` | `h(2)` |
| Copy what it holds | `await live.value(h)` | `live.value(h)` |

Rules:

- A handle can go anywhere a value can: `shared`, a call's arguments, its
  result. When it comes back to the language that owns it, it is the original
  object again (`x is thing` is true).
- A result that cannot be copied, such as a database cursor, comes back live.
  Numbers from libraries, such as numpy's, are copied when the copy is exact,
  and keep their type in Python unless the other language changed them.
- Once an object has been made live it is always shared live.
- Python runs every use of its live objects on its main thread, one at a time,
  because libraries such as `sqlite3` allow nothing else. They run between
  blocks or while Python waits for JavaScript. The same 30-second wait
  limit applies to uses of live Python objects.
- A change written without `await` (`h.total = 5;`) is sent at once; later uses
  of the same object see it. A failure in it is reported like any promise
  nobody waited for.
- Each use is one step. When many requests change the same object at once,
  put the whole change in a method of its own language and call that
  (`await counter.bump()`). Reading and writing from the other side
  (`counter.n = (await counter.n) + 1`) lets two requests read the same old
  number, so changes get lost: in a test of 200 requests, 20 at a time, most
  were (158 in one run).
- Objects stay alive until the program ends, even when nobody uses them.
- Not yet: indexing (`h[0]`), looping over a live object, and C.

### Programs that keep running

After the last block, Omnic does not stop the runtimes straight away. It asks
each one whether it still has work to do:

- JavaScript: a server listening, a timer waiting, a request in flight.
- Python: a normal (non-daemon) thread still running.

While any of them does, the program keeps running and its output keeps
appearing, labelled with its language. After one second Omnic prints a note
saying the program is still running. It ends when the work ends, or when you
press `Ctrl+C` (exit code 130). The time limit applies to blocks only, not to
this phase.

To let another program stop a server it started (a test runner, a script),
add `--control-stdin`: the run then stops, also with exit code 130, when its
standard input closes or a line containing `stop` arrives. It is not the
default, because a server started with no input at all (by a service manager,
for example) would otherwise stop at once.

Things to know:

- A block that never returns, such as Python's `server.serve_forever()` or
  Flask's `app.run()`, is stopped by the time limit. Run it with
  `--timeout 0`, or start the server in a thread so the block can end.
- `shared` is passed from block to block. Once the blocks have run, each
  runtime keeps the copy it last received; a server handler reads that copy.
  For fresh answers, [call a function](#calling-functions-across-languages)
  in the other language.
- An error in background JavaScript work, such as an exception in a request
  handler, stops the whole program, as it would stop Node.js.
- An exception in a Python thread is printed and ends that thread only, as in
  any Python program.

Exit codes:

| Code | Meaning |
| --- | --- |
| 0 | Every block ran. |
| 1 | A block failed while running. |
| 2 | The command was used wrongly, or the file could not be read. |
| 3 | The program has syntax errors or unresolved languages. Nothing ran. |
| 4 | A needed runtime is missing or too old. Nothing ran. |
| 5 | A block ran past the time limit. |
| 6 | A worker crashed or misbehaved. |
| 130 | Interrupted. |

## Inspecting

```powershell
omnic inspect program.poly
omnic inspect program.poly --json
```

Inspection shows, for every statement: its lines, the chosen language, how it
was chosen, the reasons, and any hints or notes. It then lists problems.

Inspection never executes your program. It only asks each language's parser
whether text is valid: Python's `ast` module, and Node compiling without
running.

The `--json` form is described in [CLI_INTERFACE.md](CLI_INTERFACE.md).

## Strict and permissive mode

**Strict mode is the default.** If any statement is still unresolved after
prediction, or anything has a syntax error, Omnic reports every problem and
runs nothing at all, not even the blocks before the problem. You never get half
a run because of a line Omnic could not place.

**`--permissive`** is for experiments. Unresolved statements are guessed, in
this order: style hints, then the language of the nearest decided statement,
then the first language Omnic knows. Each guess is printed as a warning with
its line. Syntax errors, unknown headers, and missing runtimes still stop the
run. A guess can be wrong in ways that do not raise an error, such as `//`
silently meaning something else, so do not rely on permissive mode for
anything that matters.

## Errors and stopping

- Errors name the original file and line, including errors inside functions
  that were defined in an earlier block. A short call trace follows.
- The first failure stops the program. Later blocks do not run.
- A failed block's changes to `shared` are discarded.
- Things your code already did (printed output, written files, network
  requests) cannot be undone.
- Omnic stops its own workers when the run ends, however it ends: success,
  failure, timeout, `Ctrl+C`, or the Omnic process being killed. Programs that
  *your code* started are yours to manage; Omnic does not stop them.

## Settings through the environment

| Variable | Meaning |
| --- | --- |
| `OMNIC_PYTHON` | Full path of the `python.exe` that should run Python blocks. Must be 3.10 or newer. Use this when Omnic is installed in one environment and your packages are in another. Syntax checks still use the Python that runs Omnic. |
| `OMNIC_NODE` | Full path of the `node.exe` to use when it is not on PATH. |
| `OMNIC_CC` | Full path of the `gcc.exe` to use for C blocks when it is not on PATH. |

No environment variable enables a classifier or any network use.

## Limits

- Python, JavaScript, HTML, CSS, and C (C only under a `[c]` header, with no
  state between C blocks).
- Data crosses between languages by copy only: through `shared`, and as the
  arguments and results of calls. There are no live shared objects.
- No interactive input.
- Detection is experimental and limited as described above.
- Developed and tested on Windows with Python 3.14 and Node.js 24. Other
  versions and systems are covered by the CI configuration, which has not been
  run yet; see [RELEASING.md](RELEASING.md).
- Omnic is not a sandbox. See [SECURITY.md](SECURITY.md).
