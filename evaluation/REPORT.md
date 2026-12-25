# Evaluation report

Read [README.md](README.md) first, especially "How far to trust the numbers".
These results show how the detector behaved on 20 short programs written by
the same author as its rules. They are **not** an accuracy estimate.

## Run 1: first run, recorded unchanged

13 November 2026. Omnic 0.1.0 before the fix described below, strict mode,
offline, Python 3.14.3, Node.js 24.14.0, Windows 11.

The 20 cases and their labels were written before the detector was run on any
of them. Nothing was changed between writing them and this run.

Statements (98 labelled in 20 programs):

| Count | Outcome |
| ---: | --- |
| 89 | Correct choices that strict mode accepts |
| 0 | Wrong choices that strict mode accepts |
| 0 | Clear cases that strict mode rejects |
| 9 | Expected rejections of ambiguous statements |
| 0 | Ambiguous statements that were decided anyway |
| 0 | Labelled statements with a boundary failure |

Whole programs (20):

| Count | Outcome |
| ---: | --- |
| 16 | Accepted and produced the expected output (of 16 expected to run) |
| 0 | Expected to run but rejected |
| 0 | Accepted but produced different output |
| 4 | Contain an ambiguous statement and were refused, as expected |
| 0 | Contain an ambiguous statement but were accepted |

One failure that the labels did not count:

- `08-comments.poly`, lines 7-8. A `/* ... */` comment on its own lines was
  reported as a separate JavaScript statement. It ran as an empty JavaScript
  block, so the output was still correct, but the inspection showed a statement
  that is not one, and the same comment between two Python statements would
  have split one Python block into two with a JavaScript block between them.

## Change made because of run 1

A comment that holds no code is now skipped like any other comment. Adapters
report this through a new `empty` field in their analysis. This is a general
fix, not a rule tuned to the case. A different example was added to the test
suite (`test_block_comment_is_a_comment_not_a_statement`).

`08-comments.poly` has therefore been **seen**: it no longer counts as
independent evidence.

## Run 2: after the fix

13 November 2026. Same environment.

The statement and program counts are identical to run 1. The unlabelled
statement in `08-comments.poly` is gone. No other result changed.

## What these runs do and do not show

They show:

- On these 20 programs the detector made no wrong accepted choice and did not
  ask for a label where the intent was clear.
- Statement boundaries matched the labels for multi-line data, functions,
  classes, `if`/`else`, `try` statements, and loops in both languages.
- All 9 statements labelled ambiguous were refused.
- The evaluation found one real defect on its first run.

They do not show:

- How often the detector is right on programs written by other people.
- How it behaves on long files, real libraries, or unfinished code.
- Anything about other Python or Node.js versions.
- Anything about a classifier. None was used.

A perfect count on a small set written by the rules' own author mostly
measures that author's blind spots. Treat it as a regression baseline. The
next useful step is cases written by someone else.

## Known weak spots, not covered by these cases

Found by reasoning about the rules, not by measurement:

- A plain assignment with two possible later definers stays unresolved even
  when a reader could tell. *(Addressed in 0.3 for plain values; see run 6.)*
- Name evidence stops for a language after a star import, `eval`, `exec`, or
  use of the global object.
- Names used only inside function bodies give no evidence. *(Addressed in 0.3;
  see run 6.)*
- A statement that is valid in a language its author did not intend is
  accepted for that language when the other language rejects its syntax. For
  example, a Python typo that happens to be valid JavaScript runs as
  JavaScript and fails there.
- Pattern evidence assumes built-in types: a Python object with its own
  `.push` method would be taken for JavaScript.

## Run 3: after adding the "same effect" rule, labels unchanged

13 November 2026. Omnic 0.2.0 in development, otherwise the same environment.

Omnic 0.2 stops asking about a statement that does exactly the same thing in
every candidate language, such as `shared["limit"] = 10`. The rule was added
because the project owner found the requests for labels too frequent. It was
not written to pass these cases, but cases 05 and 17 had been seen, so they are
not independent evidence for it.

Run against the unchanged 0.1 labels, three statements labelled
`needs-explicit` were now decided:

| Case | Line | Statement | Decided as |
| --- | --- | --- | --- |
| 05-ambiguous-setup | 1 | `shared["limit"] = 10` | Python, same effect |
| 05-ambiguous-setup | 2 | `shared["names"] = ["ada", "grace"]` | Python, same effect |
| 17-list-methods | 1 | `shared["items"] = [3, 1, 2]` | Python, same effect |

As a result, case 05 was accepted and ran, where the 0.1 labels expected it to
be refused. Every other count matched run 2.

## Run 4: the "either" label, and four new cases

13 November 2026. Same build as run 3.

**Label change.** The 0.1 labels had only `needs-explicit` for statements that
give no clue. That label mixed two different situations: statements whose
meaning depends on the language (`7 // 2`), and statements that do the same
thing whichever language runs them (`shared["limit"] = 10`). A new label,
`either`, now marks the second kind. It is defined by the statement alone, "does
the same thing in every candidate language for any data", not by what Omnic
chooses. By that definition four existing labels changed, and case 05 is now
expected to run:

| Case | Statement | Was | Now |
| --- | --- | --- | --- |
| 05 | `shared["limit"] = 10` | needs-explicit | either |
| 05 | `shared["names"] = ["ada", "grace"]` | needs-explicit | either |
| 17 | `shared["items"] = [3, 1, 2]` | needs-explicit | either |
| 17 | `shared["items"].reverse()` | needs-explicit | either |

`shared["items"].sort()` in case 17 stays `needs-explicit`: Python sorts
numbers by value, JavaScript by their text, so the result depends on the data.

**New cases 21-24** were written and labelled before Omnic was run on them.
They mix statements with the same effect everywhere and statements whose
meaning differs (`9 // 2`, `4.0`). Their result below is the first run,
unchanged.

Statements (112 labelled in 24 programs):

| Count | Outcome |
| ---: | --- |
| 104 | Correct choices that strict mode accepts |
| 0 | Wrong choices that strict mode accepts |
| 1 | Clear cases that strict mode rejects |
| 7 | Expected rejections of ambiguous statements |
| 0 | Ambiguous statements that were decided anyway |
| 0 | Labelled statements with a boundary failure |

Whole programs (24): 19 of 19 expected to run did, with the expected output;
the 5 containing a statement whose meaning depends on the language were
refused.

The one rejection is `shared["items"].reverse()` in case 17. It does the same
thing in both languages, but the rule deliberately covers only setting a shared
entry to plain values, not method calls, so Omnic asks. This is an unnecessary
question, never a wrong result.

Cases 21-24 are the only independent evidence for the new rule here, and they
were written by the rule's author. The warnings in the README still apply.

## Run 5: seven new cases, before any change

13 November 2026. Omnic 0.2.0 as committed, strict mode, offline, Python
3.14.3, Node.js 24.14.0.

Cases 25-31 were written and labelled before the detector was run on them, to
measure the next round of label requests. They were written by the rule's
author, knowing which kinds of statement the next round would target, so they
are a check of that plan, not an independent sample.

Statements (135 labelled in 31 programs):

| Count | Outcome |
| ---: | --- |
| 118 | Correct choices that strict mode accepts |
| 0 | Wrong choices that strict mode accepts |
| 7 | Clear cases that strict mode rejects |
| 10 | Expected rejections of ambiguous statements |
| 0 | Ambiguous statements that were decided anyway |
| 0 | Labelled statements with a boundary failure |

Whole programs: 21 of 25 expected to run did; 4 were refused although their
intent is clear. The 7 unnecessary questions:

| Case | Statement | Why Omnic asked |
| --- | --- | --- |
| 17 | `shared["items"].reverse()` | method calls not covered |
| 25 | `mode = "fast"`, `mode = "careful"` | two possible definers |
| 27 | `limit = 10` | its only use is inside a function body |
| 28 | `shared["steps"].reverse()` | method calls not covered |
| 29 | `label = "first"`, `label = "second"` | two possible definers |

## Run 6: fewer labels, round 2

13 November 2026. Omnic 0.3.0, same environment. Labels unchanged since run 5.

Changes: the portable form now covers `name = VALUE` and `X.reverse()`;
statements that share a variable are placed together, in the language of the
other code that uses it; adapters report names used inside function bodies.

Statements (135 labelled in 31 programs):

| Count | Outcome |
| ---: | --- |
| 125 | Correct choices that strict mode accepts |
| 0 | Wrong choices that strict mode accepts |
| 0 | Clear cases that strict mode rejects |
| 10 | Expected rejections of ambiguous statements |
| 0 | Ambiguous statements that were decided anyway |
| 0 | Labelled statements with a boundary failure |

Whole programs: 25 of 25 expected to run did, with the expected output; the 6
containing a statement whose meaning depends on the language were refused.

All 7 unnecessary questions from run 5 are gone, and no wrong choice appeared.
Chains joined with `+` (cases 20 and 31) are still asked about, as labelled:
`+` is outside the portable form, so each line's language still depends on the
others.

What this does not show: these 31 cases were all written by the author of the
rules, and 25-31 were written with this round in mind. A clean sheet here is a
regression baseline, not an accuracy figure.

## Run 7: six new cases, before prediction

13 November 2026. Omnic 0.4.0 rules, strict mode, offline, Python 3.14.3,
Node.js 24.14.0.

The owner asked for files with no headers and, without a budget for a hosted
classifier, for a local predictor. Before writing it, cases 32-37 were written
and labelled, including a new label `context:<language>` for lines whose
language a careful reader takes from the surrounding code. They were written by
the predictor's author, knowing what it would aim at.

Statements (154 labelled in 37 programs): 139 correct, 0 wrong, 1 clear case
rejected (`"Total: " + 5`), 11 expected rejections; the 3 context-only lines
were all asked about. Whole programs: 26 of 30 expected to run did.

## Run 8: local prediction and certain failures

13 November 2026. Omnic 0.5.0, same environment. Labels unchanged since run 7.

| Count | Outcome |
| ---: | --- |
| 140 | Correct choices that strict mode accepts |
| 0 | Wrong choices that strict mode accepts |
| 0 | Clear cases that strict mode rejects |
| 8 | Expected rejections of ambiguous statements |
| **3** | **Ambiguous statements that were decided anyway** |
| 0 | Labelled statements with a boundary failure |
| 3 | Context-only statements chosen as a reader would |
| 0 | Context-only statements chosen differently from a reader |
| 0 | Context-only statements Omnic asked about |

Whole programs: 30 of 30 expected to run did, with the expected output. 4
programs with an ambiguous statement were refused; **3 were accepted**.

The cost of prediction is visible here. Three statements labelled
`needs-explicit` were predicted:

| Case | Statement | Predicted | Why |
| --- | --- | --- | --- |
| 13 | `total += 5` | Python | `print(total)` follows; `total` exists in both runtimes |
| 17 | `shared["items"].sort()` | Python | Python before and after |
| 22 | `shared["half"] = 9 // 2` | Python | Python after, `// 2` clue |

In each, Python is a reasonable reading, but the program does not prove it, and
a wrong prediction could change a result without an error (JavaScript sorts
numbers as text). These lines are reported as predictions, and the labels were
not changed to make the result look better. This is the trade-off the owner
chose: fewer questions, at the price of occasional wrong guesses that the
notes make visible.

All cases are still written by the rules' author; the numbers are a regression
baseline, not an accuracy estimate.
