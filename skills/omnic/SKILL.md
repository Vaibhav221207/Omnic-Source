---
name: omnic
description: Write or change .poly files - one file mixing Python, JavaScript (Node.js) and HTML/CSS, run by Omnic with no headers and no glue code. Also compare a Python file with its JavaScript/TypeScript twin (`omnic verify`) to find every input where they behave differently.
---

# Writing .poly programs

Run: `python -m omnic run app.poly` (add `--timeout 0` for servers: each block
otherwise stops after 30 s). Check first: `python -m omnic inspect app.poly`
shows each line's language and never runs code.

## Shape
- Write plain Python and plain JavaScript in one file, top to bottom. Each
  statement is wholly one language; a loop or function never spans languages.
- Omnic finds each line's language. If it is unsure it runs nothing and names
  the line: end that line with a tag, `# py` or `// js`.
- **Fix every "predicted" note before trusting the result.** Lines valid in
  both languages are the danger: `x = 7 // 2` is integer division in Python
  but a comment in JavaScript. Tag such lines.

## Data between languages
- A top-level variable mentioned by both languages is one variable: set it in
  Python, read it in the next JavaScript block, and back. Values are copied.
- Only JSON-like values cross: numbers, text, true/false, None/null, lists,
  dicts with text keys. Not dates, sets, Maps, NaN/Infinity, or whole numbers
  beyond 2**53-1.
- `shared` is a dict (Python) / object (JS) passed block to block.

## Calling the other language
- JS calls Python: `const r = await python.fn(a, b);` (always `await`).
- Python calls JS: `r = javascript.fn(a)` (waits for promises itself).
- The function must be top level (`def`, `function`, or `const f = () => ...`)
  and its language must have run already (define it above the caller).
- Arguments and results are copies. Errors arrive in the caller as
  `python.fn failed (line N): ...`; catch with try/except or try/catch.
- Calls also work after the last block, e.g. in a Node `http` request handler.
  Python answers calls one at a time on its main thread, so a sqlite3
  connection made at top level can be used by every call.
- To pass an object itself (a db connection, a counter), wrap it: `live(x)`.
  JS then uses `await h.method(1)`. Make changes inside a method of the
  owning language; read-then-write from the other side loses updates.

## HTML and CSS
- Put the page as plain HTML (close every tag) and CSS rules in the file.
  `{{ name }}` fills from `shared` (escaped), `{{{ name }}}` raw.
- The result is in `shared.html` / `shared.css`; a JS server sends it:
  `res.end(shared.html)`. Browser JS goes inside `<script>` in the HTML.

## Servers
- Start a Node `http` server in a JS block; the program keeps running while it
  listens. Use `process.env.PORT`. Python must not block forever (no
  `serve_forever()` in a block): let JS serve and call Python functions.
- By default only Ctrl+C or killing it stops Omnic. If a tool or test must
  stop it by closing stdin, run with `--control-stdin`.

## Traps
- A Python function that calls JS which calls back a Python function waiting
  for the first one deadlocks.
- A slow Python function delays all other Python calls.
- `print` output is labelled `[python]`, `console.log` `[javascript]`;
  `--no-labels` removes the labels.

# Comparing a Python file with its JavaScript/TypeScript twin

`python -m omnic verify rules.py rules.ts --inputs inputs.jsonl` runs the same
inputs through every function both files define (snake_case matches camelCase;
`--function a=b` pairs others) in the real runtimes, and compares results,
thrown errors and changed arguments with exact value rules. Full rules:
docs/VERIFY.md. Do not write your own comparator or JSON round trip: they lose
NaN, -0, undefined keys and big integers.

For per-case output in Python use `from omnic.verify_api import compare_cases`.
`compare_cases("a.py", "b.ts", [{"id":"c1","function":"total","args":[2]}])`
returns one ordered row per case, including repeated inputs with distinct IDs.
Check `status` and `incomplete`. Both `left` and `right` include `after` plus
`value` or `error` (type and message) when observed. Pass a contract dict with
`"rules": ["error_messages_exact"]` to compare message text too. No shrinking
or files. See docs/VERIFY.md for output tags and worker lifetime.

For a report you will extend later, use `compare_groups(groups)` from the
same module. Give each group `id`, `left`, `right` and `cases`. Put new
functions in the existing group's case list; add a group for a new file
pair. Render all rows with one loop keyed by `(row["group"], row["id"])`.
Use `replay_case(groups, group_id, case_id)` to run the selected group's
prefix in fresh workers and return that case. Replay can repeat earlier side
effects; only run trusted code and cases. Pass the same contract and timeout
to both calls if you override their defaults.

- Inputs: one JSON line per call, `{"function": "order_total", "args": [ ... ]}`.
  JSON cannot hold some values: write `{"$v": "nan"}`, `{"$v": "-0"}`,
  `{"$v": "inf"}`, `{"$v": "undefined"}`, `{"$v": "tuple", "items": [...]}`,
  `{"$v": "decimal", "text": "1.10"}`. Big whole numbers are kept exactly.
- `--generate 200 --seed 1` adds edge-value variants of your inputs (empty and
  odd text, -0, NaN, halves, missing keys). Keep hand-written inputs for
  null and other shapes you care about.
- Exit 0 = no difference in the inputs tried, 7 = differences, 8 = incomplete
  (something could not be compared: never read 8 as "equal"), 2 = usage.
- Results in `--out DIR` (default `omnic-verify`): `findings.json` (each
  finding: smallest input, both results, differences, `replay` command),
  `summary.json`, `report.html` (filter, inspect, copy the replay command).
  `--json` prints the summary.
- Replay one finding: `python -m omnic verify --replay omnic-verify/findings.json
  --finding F3` (exit 7 while it still differs, 0 once fixed).
- Strict by default. Equal without a contract: Python int and a JavaScript
  number with exactly the same value, None and null, dict and object/Map with
  the same keys in the same order, set and Set, same-named errors. Different:
  None vs undefined, a missing key vs one holding null, tuple vs array, -0 vs 0,
  different error names, a value vs a thrown error, a call that changes its
  argument on one side only.
- If the task's own spec says some differences do not count, write a contract
  file and pass `--contract rules.json`; only the listed rules relax anything:
  `{"rules": ["key_order_ignored", "null_undefined_equal", "missing_equals_null",
  "sequence_kinds_equal", "negative_zero_equal", "unicode_nfc_equal"],
  "float_tolerance": {"absolute": 1e-9}, "error_kinds": {"*": "*"},
  "functions": {"name": {"rules": [...]}}}`. Use only rules the spec allows.
- Check the tool first if in doubt: `python -m omnic verify --self-test`.

