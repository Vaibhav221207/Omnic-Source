# Semantic difference catalogue: cases and probe runner

The readable catalogue is [docs/semantics](../../docs/semantics/README.md). This folder holds the
data it is generated from and the program that checks it.

## Run it

```powershell
python dev.py semantics
```

Expected: `328 cases: every recorded result matches Python 3.14 ... and Node.js 24 ...`, then the
self-test line, then the `omnic verify` check. Exit code 1 if any recorded result differs from what
the runtimes do, if the self-test fails, if `docs/semantics` is out of date, or if `omnic verify`'s
comparison disagrees with a case's contract: a real difference it would call equal, or an opt-out
that does not make the case equal once switched on (`--verify` runs only this check).

Other options:

- `python dev.py semantics --only numbers strings.length-of-emoji`: some categories or cases.
- `python dev.py semantics --write-docs`: regenerate `docs/semantics` after editing cases.
- `python dev.py semantics --check-sources`: fetch every cited page and check its `#anchor`
  (needs the network; about 175 pages).

Needs Python 3.11+ (for `tomllib`) and Node.js 24 (for `RegExp.escape` and
TypeScript type stripping). Results were recorded with Python 3.14 and Node.js 24; another version
prints a warning, and any result that changed fails.

## Layout

| Path | What it is |
| --- | --- |
| `cases/NN-<category>.toml` | One file per category: `title`, `intro`, and one `[[case]]` per trap. |
| `observers/python_observer.py` | Runs Python snippets, prints `<type> <ascii(repr)>` or `raises <Name>`. |
| `observers/javascript_observer.mjs` | Runs JavaScript (or TypeScript with `--typescript`), prints `<typeof> <util.inspect>` or `throws <Name>`. |
| `top30.toml` | The ranked list behind `docs/semantics/TOP-30.md`. |
| `run_probes.py` | Loads and validates the cases, runs the observers, compares, writes the docs. |

## Writing a case

Required keys: `id` (`<category>.<name>`), `title`, `input`, `severity` (`high`, `medium`,
`low`), `why` (the rule, from the spec or official docs), `sources` (https URLs, with an anchor
where the page has one), `ai_trap` (the translation that goes wrong), `contract` (one of the
rules in the index page). Optional: `contract_note`, `found_by`.

For each language: `python` / `python_result`, `javascript` / `javascript_result`,
`typescript` / `typescript_result`. Put code in `'''literal strings'''`; a backslash there is
literal. A snippet that assigns `result` at the start of a line is run as statements and
`result` is observed; anything else is one expression.

**Predict the result before you run it.** There is deliberately no option that writes runtime
output back into the cases. If the runner disagrees with your prediction, find out why, then fix
the case by hand. That is how the catalogue stays a set of checked claims instead of a recording.

## Rules

- Do not copy these cases into `tests/`, and do not tune Omnic's detection rules to them
  (CONTRIBUTING.md).
- Adding a language: [docs/semantics/EXTENDING.md](../../docs/semantics/EXTENDING.md).
