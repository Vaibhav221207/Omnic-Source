# Task: expense tracker (same spec for both versions)

A small team has existing Python data code and an existing Node.js web stack, so:
- **Python** must store the expenses (SQLite, standard library `sqlite3`) and compute the
  statistics (standard library only).
- **JavaScript (Node.js)** must run the web server (built-in `http` module only) and serve
  the page and the JSON API.
No third-party packages (no pip, no npm installs). Python 3.10+ and Node.js 20+ are available.
Runs on Windows.

## How it starts
ONE command starts everything (write it in `RUN.txt`, one line). It reads the port from the
environment variable `PORT` (0 = any free port) and, once ready to serve, prints a line on
standard output containing `http://127.0.0.1:<port>/` with the real port. Stopping that one
process (or closing its stdin, or Ctrl+C) must stop everything it started.

## HTTP interface (exact)
- `GET /` -> 200, an HTML page with a form to add an expense and a monthly summary view.
- `POST /api/expenses` with JSON body `{"amount": number, "category": text, "date": "YYYY-MM-DD"}`
  -> 201 with JSON `{"id": integer}`.
  Invalid input -> 400 with JSON `{"error": text}`: amount missing, not a number, or <= 0;
  category missing or empty after trimming; date missing or not a real calendar date
  in YYYY-MM-DD form; body not valid JSON.
- `GET /api/summary?month=YYYY-MM` -> 200 with JSON
  `{"month": "YYYY-MM", "count": integer, "total": number, "median": number,
    "by_category": {category: number}}`
  for expenses whose date is in that month. Money values rounded to 2 decimals.
  A month with no expenses: count 0, total 0, median 0, by_category {}.
  Missing or malformed month -> 400 with JSON `{"error": text}`.
- Many requests may arrive at once; none may be lost.

## Deliverable
The source files, `RUN.txt`, and nothing else needed. Test it yourself before you finish.
