# Omnic

**Early source preview (0.8.0)** - run mixed-language programs locally and compare
Python and JavaScript/TypeScript implementations to find behavioral differences.

[Try the verifier](#try-the-verifier) | [Quick start](docs/QUICKSTART.md) |
[Report an issue](https://github.com/Vaibhav221207/Omnic-Source/issues)

Omnic runs one program made of blocks written in different languages. Each
block runs in its own runtime, and the blocks pass data to each other through
a container called `shared`.

```text
[python]
shared["number"] = sum([2, 3, 5])
print("Python produced", shared["number"])

[javascript]
shared.number *= 3;
console.log("JavaScript changed it to", shared.number);

[python]
print("Python reads", shared["number"])
```

```text
> omnic run hello.poly
[python] Python produced 10
[javascript] JavaScript changed it to 30
[python] Python reads 30
```

This repository contains two things:

- **`omnic`**, a command-line runner for `.poly` files.
- **Omnic Studio**, a VS Code extension for editing, inspecting, and running
  them. It lives in [studio/](studio/README.md).

## Status

This is the Windows-focused 0.8.0 source preview. It is not a stable package
release, and Omnic has not been published to a package index or the VS Code
Marketplace. Other operating systems and CI runtime combinations are not yet
verified. The runner and verifier are local tools, not a security sandbox.

- **Supported languages: Python and JavaScript (Node.js), HTML and CSS for
  pages, and C (gcc) under a `[c]` header.** No other language is supported. The runner is built around
  language adapters so more can be added, and each one must come with its own
  tested adapter first. See [docs/ADAPTERS.md](docs/ADAPTERS.md).
- **Most files need no headers or tags.** Omnic works out each line's language
  from syntax and local rules, and predicts the rest from the code around it.
  Every prediction is reported. When the clues truly conflict, it stops and
  asks you to label the line. Detection is experimental and runs entirely on
  your machine.
- **Omnic is not a security sandbox.** Programs run with your own permissions
  and can read files, use the network, and start other programs. Only run
  `.poly` files you trust. See [docs/SECURITY.md](docs/SECURITY.md).

## Install

You need **Python 3.10 or newer** and, for JavaScript blocks, **Node.js 20 or
newer** on PATH. C blocks also need **gcc** (on Windows, for example
MinGW-w64). Omnic itself has no other dependencies and needs no API key, model
download, or paid service.

For JavaScript-only verification, Node.js 20 or newer is sufficient. Use
**Node.js 24.x** for native TypeScript and the full verifier self-test; a
current Node.js 22 release with native type stripping also supports TypeScript.

Start in PowerShell. Install Git, Python and Node.js if you have not already:

```powershell
git clone https://github.com/Vaibhav221207/Omnic-Source.git
Set-Location Omnic-Source
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install .
& .\.venv\Scripts\python.exe -m omnic doctor
& .\.venv\Scripts\python.exe -m omnic run examples\hello.poly
& .\.venv\Scripts\python.exe -m omnic verify --self-test
```

This installs from the source checkout, with no existing wheel required. The
first install may download standard Python build tools; Omnic needs no model,
API key or paid service. The explicit virtual-environment interpreter avoids
PATH or activation-script issues. `omnic doctor` lists available runtimes.

For prebuilt packages, check [GitHub Releases](https://github.com/Vaibhav221207/Omnic-Source/releases).
Use the wheel or VSIX only when the matching asset is actually attached to a
release; a source checkout does not contain built installers. To build your
own packages, see [docs/RELEASING.md](docs/RELEASING.md).

Omnic Studio includes the runner in its packaged VSIX, so you do not need a
separate pip install when using the extension. See [studio/README.md](studio/README.md).

A step-by-step first session is in [docs/QUICKSTART.md](docs/QUICKSTART.md).

## Try the verifier

After the source installation above, run the built-in comparison smoke test
from the checkout:

```powershell
& .\.venv\Scripts\python.exe -m omnic verify --self-test
```

It runs known Python/JavaScript examples and checks that their expected differences,
matching results and incomplete observations are classified correctly.

To compare your own two implementations, provide a JSON Lines input file
and run, for example:

```powershell
& .\.venv\Scripts\python.exe -m omnic verify prices.py prices.ts --inputs inputs.jsonl --out omnic-verify
```

See [the verifier guide](docs/VERIFY.md) for supported functions, input syntax,
equivalence rules, the HTML report, and replay. TypeScript support requires an
appropriate Node runtime or compiling to JavaScript first. Results apply only
to the supplied cases: matching observations are evidence, not a proof of
equivalence. Omnic is not a security sandbox; compare only code you trust.

### Real-world reports

Cross-language testing with Omnic has helped identify reproducible discrepancies.
The original reports contain the actual cases and expected behavior:

- [Calendar/Zeller congruence report (TheAlgorithms/Python #15990)](https://github.com/TheAlgorithms/Python/issues/15990)
- [JSONPath boolean and number comparison report (#50)](https://github.com/jg-rp/python-jsonpath-rfc9535/issues/50)
- [Liquid loop limit report (#239)](https://github.com/jg-rp/liquid/issues/239)
- [WKT keyword case report (#65)](https://github.com/cschwarz/wkx/issues/65)

These links document reports, not a claim that every report has been accepted or
merged, or that Omnic outperforms every alternative.

Use [`compare_cases` from Python](docs/VERIFY.md#compare-named-cases-from-python) to get both results and changed arguments for each input in order.

## Commands

| Command | What it does |
| --- | --- |
| `omnic run FILE` | Runs the program. Stops at the first failure. |
| `omnic inspect FILE` | Shows statement boundaries, candidate languages, the chosen language, and the reasons. Runs nothing. |
| `omnic doctor` | Checks that the runtimes are installed. |
| `omnic verify A.py B.ts --inputs FILE` | Runs the same inputs through functions in a Python file and its JavaScript/TypeScript twin and reports every difference, with exact value rules. See [docs/VERIFY.md](docs/VERIFY.md). |

Useful options:

| Option | Meaning |
| --- | --- |
| `--timeout SECONDS` | Time limit for each block. Default 30. `0` means no limit. |
| `--permissive` | Experimental. Guess uncertain languages and warn, instead of stopping. |
| `--no-labels` | Print program output without the `[language]` prefix. |
| `--control-stdin` | Stop the run when standard input closes or a line containing `stop` arrives (for test runners and tools that start a server). |
| `--json`, `--events` | Machine-readable output. See [docs/CLI_INTERFACE.md](docs/CLI_INTERFACE.md). |
| `--classifier-command CMD` | Optional. Ask a program of your choice about statements local rules cannot decide. See [docs/PRIVACY.md](docs/PRIVACY.md). |
| `--offline` | Never use a classifier, even if one is named. |
| `--no-predict` | Ask about every line rules cannot decide, instead of predicting from nearby code. |

## Saying which language a block is in

There are three ways, from most to least explicit:

1. **Headers.** A line holding only `[python]`, `[javascript]`, or `[c]` (also
   `[py]`, `[js]`, `[node]`) starts a block that runs until the next header.
   `[auto]` switches back to detection. C is used only under its header.
2. **Tags.** Outside headers, end a line with `# py` or `// js` to label that
   statement.
3. **Detection.** Outside headers, untagged statements are decided by evidence:
   - only one language accepts the syntax (`const x = 1;`, `def f():`);
   - a name it uses exists in only one runtime (`print`, `console`, or a
     variable an earlier statement defined);
   - it uses a method or access form only one language has (`.push(...)`,
     `.append(...)`, `shared.name`);
   - it does exactly the same thing in both languages, such as
     `shared["limit"] = 10` or `mode = "fast"`, so it can run wherever the
     code that uses it runs.

   - it would always fail in one language, such as `"Total: " + 5` in Python,
     or `user.age = 30` when `user` was just given a dictionary.
4. **Prediction.** A line that is valid in both languages and none of the
   above decides takes the language of the code just before and after it,
   helped by clues inside the line (such as `// 2` reading as division). It is
   decided only when those clues agree clearly. Each predicted line is
   reported in one note when you run, and marked in the editor:

```text
> omnic run bill.poly
bill.poly: note: predicted the language of line 2 from nearby code. `omnic inspect` shows why; a tag changes it.
[python] Splitting the bill
[python] Each pays 22
```

When even prediction cannot decide, for example Python before the line and
JavaScript after it, Omnic reports the line and the reasons, and runs nothing:

```text
> omnic run needs-a-tag.poly
needs-a-tag.poly:2: error: Line 2 could be Python or JavaScript, and Omnic will not guess. End the line with a tag (`# py` or `// js`) or put a header ([python] or [javascript]) above it.
    - valid as Python and JavaScript, and nothing in it rules either one out
    - Omnic could not predict it with enough support (Python: the code before it (line 1) is Python; ... | JavaScript: the code after it (line 3) is JavaScript)
    - In Python: `//` is floor division (7 // 2 is 3)
    - In JavaScript: `//` starts a comment; the rest of that line is ignored
Nothing was run.
```

`--no-predict` turns prediction off, so every such line is asked about.

The rules and the predictor are rules of thumb, not measurements. Omnic reports
them as reasons and never as a probability. The [evaluation](evaluation/README.md) describes what
has and has not been measured.

## Pages: HTML and CSS

HTML and CSS can sit in the same file, with no headers. An HTML block fills
its `{{ placeholders }}` from `shared` and is added to `shared["html"]`; CSS is
added to `shared["css"]`. Code after them can serve the result:

```text
shared["title"] = "Corner bookshop"

<!doctype html>
<html>
<head><title>{{ title }}</title></head>
<body><h1>{{ title }}</h1></body>
</html>

h1 { color: #2a5d84; }

const http = require("http");
http.createServer((request, response) => {
  response.end(request.url === "/style.css" ? shared.css : shared.html);
}).listen(8322);
```

`{{ name }}` is made safe for HTML; `{{{ name }}}` inserts the value as it is.
`examples/website.poly` is a complete small site. Details are in the
[user guide](docs/USER_GUIDE.md#html-and-css).

## Calling functions across languages

`shared` passes data from block to block. To get an answer while the program
is running, call a function in the other language:

```text
def search(text):
    return [book for book in books if text.lower() in book["title"].lower()]

const found = await python.search("dune");     // JavaScript calls Python

print(javascript.formatPrice(9.5))             # Python calls JavaScript
```

In JavaScript the call returns a promise, so use `await`. In Python it simply
returns the value. Arguments and results are copied and must be values that
can be shared. A web server can call the other language for every request;
`examples/dynamic-site.poly` does exactly that. Details are in the
[user guide](docs/USER_GUIDE.md#calling-functions-across-languages).

A call also carries changes to plain variables that Python and JavaScript
both mention. For example, if JavaScript sets `total = 10` and then runs
`await python.add(5)`, a Python function that adds 5 to the global `total`
leaves JavaScript with 15. Concurrent increments can still lose updates.
See [plain variables](docs/USER_GUIDE.md#plain-variables).

Python handles calls one at a time on the thread that runs its blocks.
A slow function holds up later calls. While Python waits for JavaScript,
it can answer callbacks. A call fails with an error only when the Python
block or call ahead of it has run for 30 seconds; a queue of short calls just
waits its turn. See [calling functions](docs/USER_GUIDE.md#calling-functions-across-languages).

On Windows the two programs pass calls straight to each other over a private
local pipe; elsewhere calls go through Omnic. A call that a JavaScript block
does not `await` is started before the next Python block runs, but may still be
running.

## Live objects

Calls and `shared` copy their values. To let the other language use the
object itself, a database connection or a table of data, wrap it in `live()`:

```text
import sqlite3
conn = sqlite3.connect("shop.db")
shared["db"] = live(conn)                         # Python keeps the object

const db = shared.db;                             // JavaScript uses it
const rows = await db.execute("select * from items");
console.log(await rows.fetchall());
```

Each use goes back to the language that owns the object, so both see the same
object. From JavaScript every use is awaited; from Python it simply returns.
Results that cannot be copied, like the cursor above, come back live too.
Details are in the [user guide](docs/USER_GUIDE.md#live-objects).

## Web servers and other programs that keep running

A program does not have to end with its last line. If a runtime still has
work to do, such as a web server listening, Omnic keeps the program running
and keeps showing its output until you press Ctrl+C:

```text
import datetime
shared["started"] = datetime.datetime.now().strftime("%H:%M:%S")

const http = require("http");
http.createServer((request, response) => {
  response.end("Python started this site at " + shared.started);
}).listen(8321, () => console.log("Open http://127.0.0.1:8321/"));
```

```text
> omnic run site.poly
[javascript] Open http://127.0.0.1:8321/
site.poly: note: the program is still running (for example a server or a timer). Press Ctrl+C to stop it.
```

JavaScript blocks may use `await` at the top level. A block that itself never
returns, such as a Python `serve_forever()`, needs `--timeout 0`. See
`examples/web-server.poly` and the [user guide](docs/USER_GUIDE.md#programs-that-keep-running).

## C blocks

A `[c]` block is compiled with gcc as the body of `main()`, so it holds
statements; `#include` lines may go anywhere in it. Each C block is a separate
program: its variables do not carry over to the next C block. It reads and
writes shared data through functions:

```text
[python]
shared["samples"] = [12.5, 17.25, 9.75]

[c]
double sum = 0;
for (size_t i = 0; i < shared_len("samples"); i++) sum += shared_num_at("samples", i);
shared_set_num("sum", sum);

[javascript]
console.log(shared.sum);
```

Nested records and lists are reached with paths, such as
`shared_path_num("/config/sizes/2")`. If a C block crashes, Omnic names the
line where it happened. The full list of functions is in the
[user guide](docs/USER_GUIDE.md#c).

## Sharing data

A variable that both languages mention is one variable for the whole file. Set
it in one language and the other uses it, with no `shared`, no header and no
glue code:

```text
total = 0
for n in [1, 2, 3]:
    total += n
print("python total", total)

const doubled = total * 2;
console.log("js doubled", doubled);
```

```text
> omnic run sums.poly
[python] python total 6
[javascript] js doubled 12
```

The newest value reaches each block just before it runs (the last write wins),
so using a variable inside a block is as fast as in a single language. A
variable that only one language uses stays there. Functions, classes, modules
and other values that cannot be copied do not cross: if a block needs one,
Omnic stops at that line and says why (call a function with
`await python.name(...)` instead). A line that could be either language and
means something different in each still needs a tag such as `// js`.

`shared` still works and is the way to share data under a name of your choice.
It is a dictionary in Python and a plain object in JavaScript. It may
hold text, booleans, `None`/`null`, finite numbers, lists/arrays, and
dictionaries/objects with text keys, nested to any reasonable depth. Anything
else (functions, sets, dates, class instances, `undefined`, `NaN`) is rejected
with a message naming the entry. Details and the fine print on numbers are in
[docs/USER_GUIDE.md](docs/USER_GUIDE.md#shared-data).

## Documentation

| Document | For |
| --- | --- |
| [docs/QUICKSTART.md](docs/QUICKSTART.md) | Your first program in ten minutes. |
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | Everything about writing and running `.poly` files. |
| [docs/TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Error messages and what to do about them. |
| [docs/PRIVACY.md](docs/PRIVACY.md) | What leaves your machine (by default: nothing). |
| [docs/SECURITY.md](docs/SECURITY.md) | What Omnic does and does not protect against. |
| [docs/ADAPTERS.md](docs/ADAPTERS.md) | The language-adapter interface. |
| [docs/CLI_INTERFACE.md](docs/CLI_INTERFACE.md) | JSON output and exit codes for tools. |
| [docs/VERIFY.md](docs/VERIFY.md) | `omnic verify`: comparing a Python file with its JavaScript/TypeScript twin. |
| [docs/semantics](docs/semantics/README.md) | 328 checked differences between Python and JavaScript/TypeScript. |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the code is organised. |
| [docs/RELEASING.md](docs/RELEASING.md) | Building and trying the packages. |
| [evaluation/README.md](evaluation/README.md) | The detection evaluation set and its report. |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Working on Omnic. |
| [CHANGELOG.md](CHANGELOG.md) | What changed in each version. |

## Licence

Omnic is released under the MIT licence. See [LICENSE](LICENSE). The Omnic
Studio extension carries the same licence.
