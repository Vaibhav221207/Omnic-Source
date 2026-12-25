# Contributing

## Set up

You need Python 3.10+ and Node.js 20+. The runner has no Python dependencies,
so no virtual environment is required to work on it.

```powershell
python dev.py check          # are the runtimes found?
python dev.py demo           # runs examples/hello.poly
python dev.py test           # Python tests (about a minute)
python dev.py test-studio    # extension tests; installs build tools the first time
```

`python dev.py` with no arguments lists every shortcut.

## Layout

| Folder | Contents |
| --- | --- |
| `src/omnic/` | The runner. Start with [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). |
| `src/omnic/adapters/` | Language adapters. See [docs/ADAPTERS.md](docs/ADAPTERS.md). |
| `studio/` | The VS Code extension (TypeScript). |
| `tests/` | Python tests, standard library `unittest` only. |
| `evaluation/` | The detection evaluation set. Read its README before touching it. |
| `examples/` | Example programs; each has an expected result in `tests/test_examples.py`. |
| `docs/` | Documentation. |
| `tools/` | Release check, build, and clean-install trial. |

## Rules that keep the product honest

1. **Behaviour changes come with tests** that fail without the change. Changes
   to execution or detection need behavioural tests, not only unit tests of
   helpers.
2. **Tests stay offline.** No test may contact a network service. Classifiers
   are simulated.
3. **Strict mode never guesses.** A new detection rule may only decide a
   statement when it shows the statement would fail in the other candidate
   languages. Style clues are hints.
4. **No probabilities for rules.** Do not add a numeric confidence to local
   evidence.
5. **The evaluation set is not for tuning.** Do not change a rule to make an
   evaluation case pass, and do not add evaluation cases to `tests/`. If a case
   exposes a bug, fix the general cause, add a *different* regression test, and
   record the case as seen in `evaluation/REPORT.md`.
6. **A language is supported only with a tested adapter.** See the checklist in
   [docs/ADAPTERS.md](docs/ADAPTERS.md). Do not describe Omnic as supporting a
   language, or "any language", before that.
7. **The core stays language-neutral.** Nothing outside `adapters/` may mention
   a specific language.
8. **The editor stays a thin client.** No detection or execution logic in
   `studio/`. If the extension needs to know something, add it to the JSON
   interface and document it in [docs/CLI_INTERFACE.md](docs/CLI_INTERFACE.md).
9. **No hosted service without verified documentation.** Before adding a client
   for any online service, confirm its endpoint, request format, price or free
   tier, and data handling from the provider's own pages, and record what was
   checked and when.
10. **Nothing personal in the repository.** No keys, no personal paths, no
    e-mail addresses. `python dev.py release-check` looks for them.

## Style

- Python: standard library only, type hints, plain names, comments that say
  why. Line length about 100.
- Error messages are for the person running the program: say what happened,
  where, and what they can do.
- Keep documents in step with behaviour. If you change what a command prints or
  accepts, update the user guide and the interface reference in the same
  change.

## Before you finish

```powershell
python dev.py test
python dev.py test-studio
python dev.py release-check
```

If you changed the extension, also run `python dev.py test-vscode`.
If you changed detection, run `python dev.py eval` and compare with
`evaluation/REPORT.md`; report differences rather than hiding them.
