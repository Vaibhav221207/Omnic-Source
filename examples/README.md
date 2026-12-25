# Examples

Run any of these from the project folder with `omnic run examples/NAME`, or
look first with `omnic inspect examples/NAME`. All of them run offline.
`tests/test_examples.py` checks that each one still behaves as described here.

| File | Shows | Result |
| --- | --- | --- |
| `hello.poly` | Headers and `shared`: Python makes a number, JavaScript changes it, Python reads it back. | Three labelled lines, exit code 0. |
| `headerless.poly` | No headers: every line's language is worked out from syntax and names. | Three labelled lines, exit code 0. |
| `tags.poly` | Inline tags for lines that are valid in both languages and mean different things. | `3` from Python's `//`, `72` from JavaScript's `+`. |
| `report.poly` | A small realistic task: Python summarises numbers, JavaScript formats them, Python prints. | Three lines of a report. |
| `c-stats.poly` | Python → C → JavaScript. The C block is compiled with gcc and reads and writes `shared` through `shared_*` functions. Needs gcc. | `mean 13.00, standard deviation 2.53`. |
| `sales-report.poly` | Everyday data work with no headers and no `shared`: JavaScript cleans orders, Python does statistics, JavaScript prints. Plain variables cross. | `4 orders (1 skipped), total $455.75, median $100.25` and three region lines. |
| `needs-a-tag.poly` | A line Omnic cannot place: `7 // 2` means 3 in Python and 7 in JavaScript, and the code before and after it disagree, so even prediction cannot decide. | Refused with an explanation, exit code 3. Nothing runs. Add `# py` to line 2 and it prints 3. |
| `web-server.poly` | A tiny website with no headers: Python prepares data, JavaScript serves it as a web page. The program keeps running. | Prints `Open http://127.0.0.1:8321/`; open it in a browser. Press Ctrl+C to stop. Set `PORT` to use another port. |
| `website.poly` | A whole small website in one file with no headers: Python data, an HTML page with `{{ placeholders }}`, CSS, and a JavaScript server. | Prints `Open http://127.0.0.1:8322/`; the page lists three books and a total. Ctrl+C stops it. |
| `dynamic-site.poly` | A site that answers each visitor with fresh data: the JavaScript server calls a Python function for every search, while the program runs. No headers. | Prints `Open http://127.0.0.1:8323/`; type in the box and the list changes. Ctrl+C stops it. |
| `todo-app.poly` | A to-do list site: Python keeps tasks in SQLite, the JavaScript server calls Python for every request. No headers. `tests/test_showcase.py` uses it like a visitor. | Prints `Open http://127.0.0.1:8324/`. |
| `python-server.poly` | The other direction: a Python web server (standard library) asks JavaScript to render each page and to hash it with Node's `crypto`. No headers. | Prints `Open http://127.0.0.1:8325/`; the page lists stock, `POST` JSON adds an item. Ctrl+C stops it. |
| `error-line.poly` | A JavaScript error inside a function defined in an earlier block. | The error names line 5 and the calling line 15, exit code 1. The last block does not run. |
