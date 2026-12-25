# Detection evaluation

This folder holds programs used to **measure** language detection. They are
kept apart from `tests/`, which holds the examples the rules were **built**
against. Mixing the two would make any measurement meaningless.

```powershell
python dev.py eval
```

The evaluation runs offline in strict mode with the local detector only. No
classifier is used and nothing leaves the machine.

## What is here

| File | Contents |
| --- | --- |
| `cases/*.poly` | 37 small mixed-language programs. |
| `labels.json` | For each program: every statement's first line, its length in lines, and the intended language, plus the expected output. |
| `run_eval.py` | Compares Omnic's inspection and output with the labels. |
| `REPORT.md` | Results of each recorded run, and what was changed because of them. |

Besides `python` and `javascript`, two labels describe statements whose
language cannot be read from the code:

- `needs-explicit`: the meaning depends on the language and nothing shows
  which was intended, for example `shared["half"] = 9 // 2`. The right
  behaviour is to ask, and a program containing one is expected to be refused.
- `either`: the statement does the same thing in every candidate language for
  any data, for example `shared["limit"] = 10`. Any choice is correct; asking
  is an unnecessary question.

- `context:<language>`: valid in both languages; the code alone does not say
  which is meant, but a careful reader would choose this one from the
  surrounding code (added in 0.5 to measure the predictor).

These labels are decided from the program itself, never from what Omnic
chose. Labels changed once, in 0.2, when `either` was introduced; REPORT.md
lists every change.

## What the report counts

Outcomes are reported separately because they mean different things:

| Outcome | Meaning | How bad |
| --- | --- | --- |
| Correct, accepted | Omnic chose the intended language. | Good. |
| **Wrong, accepted** | Omnic chose a different language and would run it. | The worst outcome: silent misbehaviour is possible. |
| Clear but rejected | The intent is clear to a reader; Omnic asked for a label anyway. | An annoyance, never a wrong result. |
| Expected rejection | The statement is ambiguous and Omnic asked. | Good. |
| Ambiguous but decided | Labelled ambiguous; Omnic chose anyway. | Needs a look: the label or the rule is wrong. |
| Boundary failure | Omnic split the statements differently from the labels. | A segmentation bug. |

Whole programs are counted too: accepted with the expected output, wrongly
rejected, accepted with different output, and correctly refused.

## How far to trust the numbers

Not far. Be precise about what was and was not shown:

- **The cases and the rules have the same author.** The cases were written and
  labelled before the detector was run on them, and the first run was recorded
  unchanged. But someone who wrote the rules also tends to write programs the
  rules handle. A result on this set says the detector behaves as its author
  expects on programs its author thinks of. It does not estimate accuracy on
  other people's programs.
- **Twenty programs is a small sample.** A perfect score on 98 statements
  cannot support a claim such as "99% accurate".
- **The programs are short and tidy.** Real files are longer, use libraries,
  and contain half-finished code.
- **Only two runtime versions were used**, those named in the report.

So the report is useful for one thing: catching regressions and concrete
failures. It must not be quoted as an accuracy figure.

## Rules for keeping it meaningful

1. Do not change a detection rule in order to make a case here pass.
2. Do not copy these cases into `tests/`.
3. If a case exposes a bug, fix the general cause, add a *different* example
   to `tests/`, and note in `REPORT.md` that the case has now been seen. A seen
   case no longer counts as independent evidence.
4. Write labels before running the detector on a new case, and record the
   first result unchanged.
5. Never label a statement by looking at what the detector chose.

## Making it better

The most valuable addition is cases written by someone else, ideally taken
from real tasks. To add one:

1. Put the program in `cases/` with the next number.
2. Add its entry to `labels.json` **before running anything**: each
   statement's exact first line of code, how many lines it spans, and
   `python`, `javascript`, or `needs-explicit`; then the exact expected output
   with `[language]` prefixes, or `null` if the program should be refused.
3. Run `python dev.py eval` and add the result to `REPORT.md` as a new run.

A `label error` from the script means a label does not match the file's text.
Fix the label's text or line count, never its language.
