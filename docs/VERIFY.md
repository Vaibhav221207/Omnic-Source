# `omnic verify`: compare two implementations of the same functions

`omnic verify` runs the same inputs through a Python function and its JavaScript or TypeScript
twin, in the real runtimes, and reports every input where they behave differently. It is step 1
of [STRATEGY.md](STRATEGY.md).

```powershell
omnic verify prices.py prices.ts --inputs inputs.jsonl
```

Omnic runs your code with your own permissions. It is not a security sandbox: only compare code
you trust.

JavaScript-only verification works with Node.js 20 or newer. Native TypeScript
requires a runtime with built-in type stripping enabled; Node.js 24.x is
recommended. A current Node.js 22 release also supports native TypeScript. The
full `omnic verify --self-test` includes TypeScript cases. Compile TypeScript
projects to JavaScript first if they use syntax that native type stripping does
not support.

## Compare named cases from Python

Use `compare_cases` when you need one result per input, including matches and repeated
inputs. This example runs against the built-in self-test files after installing Omnic.

```python
from pathlib import Path
import omnic
from omnic.verify_api import compare_cases

folder = Path(omnic.__file__).parent / "verify" / "selftest"
cases = [
    {"id": "positive", "function": "floor_div", "args": [3, 2]},
    {"id": "negative", "function": "floor_div", "args": [-3, 2]},
]
rows = compare_cases(folder / "pair.py", folder / "pair.mjs", cases)
for row in rows:
    print(row["id"], row["status"], row["incomplete"])
```

The output is `positive same []` and `negative different []`. The second call returns
−2 on the left and −1 on the right. Replace the paths with your own trusted files.

- Each case has exactly three fields. Use a unique nonempty string `id`, a left-side
  `function` name (or `left_name=right_name`) and an `args` list using the [input
  format](#inputs). Omnic matches snake_case to camelCase when unambiguous. Use the
  tagged forms for non-finite numbers. An empty batch returns an empty list.
- The API reads the batch before calling the functions. Each nonempty batch loads the
  two files in fresh workers, then processes the cases in order. Module state survives
  between calls. Omnic does not shrink, merge or replay them, or write report files.
  The optional `timeout` is positive seconds per side, default 10, and must be within the platform limit. If either worker
  provides no call observation, both restart before the next case. Omnic keeps any
  observation already recorded for that case. Restarting does not undo external effects.
- Each row preserves `id`, `function` and the original `args`. Its `status` is `same`,
  `different` or `incomplete`. Check `incomplete` for reasons or unknown paths even if
  `differences` contains a proven mismatch. A missing observation is `None`. Invalid
  requests raise `omnic.errors.UsageError`. Workers that fail to load can raise
  `omnic.errors.WorkerCrashed`.
- `left` and `right` each contain `after` (the arguments after the call), `awaited`,
  and either `value` or `error` with the original `type` and `message`. Use the row
  status for equality. The values below are a JSON-friendly display of the observations.
- Pass the same [contract](#the-contract-explicit-opt-outs) as a dictionary. For example,
  `contract={"error_kinds": {"ValueError": "RangeError"}, "rules": ["error_messages_exact"]}`
  accepts those two names as a pair and requires identical message text.

| Observation | Display in a row |
| --- | --- |
| Ordinary numbers, text, booleans, null, lists and string-keyed records | Corresponding JSON values |
| Negative zero, non-finite numbers and undefined | `{"$": "-0"}`, `{"$": "NaN"}`, `{"$": "+Infinity"}`, `{"$": "-Infinity"}`, `{"$": "undefined"}` |
| Integral value outside the safe range | `{"$": "integer", "decimal": "9007199254740993"}` |
| Tuple | `{"$": "tuple", "items": [1, 2]}` |
| Record containing a `$` key, non-text keys or other rich types | `{"$": "observed", "tree": ...}` containing the original typed observation |

### Add a function or a module pair without changing the report

Keep your source pairs and named cases in one list. `compare_groups` gives
your report the same row shape as `compare_cases`, plus `group`. For
example, using the files and cases from the example above:

```python
from omnic.verify_api import compare_groups, replay_case

groups = [
    {"id": "division", "left": folder / "pair.py", "right": folder / "pair.mjs",
     "cases": cases},
]

# Later: add one case without changing the report or replay code below.
cases.append({"id": "exact", "function": "floor_div", "args": [6, 2]})

for row in compare_groups(groups):
    print(row["group"], row["id"], row["status"], row["incomplete"])

case = replay_case(groups, "division", "negative")
print(case["status"], case["incomplete"])
```

To add a function from the same files, append a case with that function name
(use `left_name=right_name` to pair unlike names). For a separate module pair,
append a group with a new `id`, the two source paths and its own `cases`.
Keep group IDs unique and case IDs unique within each group. Use
`(row["group"], row["id"])` to identify rows in your report and pass the same
two IDs to replay. No new dispatch or report branch is needed.

Groups run in input order, with fresh workers for each nonempty group and
shared module state between calls in that group. Both APIs take the same
optional `contract` and `timeout` as `compare_cases`; they apply to all groups.
Replay starts fresh and runs the selected group's cases from the beginning
through the requested case, returning just that row. It does not run other
groups or later cases. Use the original ordered cases and settings to
reproduce the same call history; nondeterministic code or external state can
still change the result.

Only load code and cases you trust. Replay can repeat side effects from the
earlier calls, such as updating a file or a database. Neither API writes a
report; render the returned rows in your existing report.

## Three outcomes, never mixed up

| Exit | Outcome | Meaning |
| --- | --- | --- |
| 0 | no difference | Every input ran on both sides and every result, thrown error and changed input matched under the contract. This is evidence for the inputs tried, not proof for all inputs. |
| 7 | difference found | At least one input behaves differently. Each finding has the original input (or the smallest found if shrinking was requested), both results, and a replay command. |
| 8 | incomplete | Something could not be compared faithfully, and nothing different was found in what could be. Never reported as "no difference". |
| 2, 4, 6 | as for `omnic run` | Bad arguments, missing runtime, observer crash. |

A run that finds a difference **and** is incomplete exits 7; the incomplete items are still listed.

"Incomplete" happens when:
- a result or a changed input cannot be encoded without losing information (a function, a socket,
  a cyclic structure, an object with private state);
- an input cannot be represented on one side (a Python integer above 2**53 given to JavaScript as a
  number; the input is skipped on both sides, never rounded);
- a call ran out of time, or an observer process ended;
- fewer inputs ran than were asked for;
- shrinking a finding gave up before reaching a smallest input (the finding is kept, marked as
  not fully shrunk).

## How values are observed

Each language has an *observer*: a small program that runs inside that runtime, calls the
function with native values, and describes the result as a typed tree **before anything is
converted**. The comparison core only sees these trees; it contains no knowledge of any language.

| Value | Observed as |
| --- | --- |
| whole numbers | `int` with the exact decimal digits (Python `int`, JavaScript `BigInt`) |
| floating-point numbers | `float` with the exact 64 bits (Python `float`, JavaScript `number`); `-0` and NaN kept |
| text | `str`, exact code points; lone surrogates kept |
| absence | `None`, `null`, `undefined` are three different kinds; a missing key is the absence of an entry |
| sequences | `list` (Python list, JavaScript Array; holes kept) and `tuple` (Python tuple) |
| mappings | `map` with the entries in order and each key's own kind (Python dict, JavaScript object or Map) |
| sets | `set` (Python set/frozenset, JavaScript Set) |
| bytes | `bytes` as hex (Python bytes/bytearray, JavaScript Uint8Array/Buffer) |
| exact decimals | `decimal` with its digits and exponent (Python Decimal) |
| dates and times | `instant` (Python aware datetime, JavaScript Date), `datetime` (naive), `date` |
| thrown errors | `error` with its name and message |
| records | `object` with its type name and fields (dataclasses, plain classes, class instances) |
| anything else | `opaque`: the call is reported as incomplete |

Promises and coroutines are awaited; that a result was awaited is recorded, and an awaited result
on one side only is a difference.

The arguments are observed again after the call, so a function that changes its input on one
side only is reported.

## When two results are equal (strict by default)

Results are equal only when they are the same kind with exactly the same value, with these
**natural pairs** treated as one kind, because they are how each language spells the same thing:

| Python | JavaScript / TypeScript | Equal when |
| --- | --- | --- |
| `None` | `null` | always |
| `bool` | `boolean` | same value |
| `int` | `number` | the number is whole and holds exactly the same value: `5` equals `5`, but `9007199254740993` does not equal `9007199254740992` |
| `int` | `BigInt` | same value |
| `float` | `number` | same 64 bits, except that every NaN equals every NaN; `-0` is not `0` |
| `str` | `string` | same code points |
| `list` | `Array` | same items in the same order |
| `dict` | plain object or `Map` | same keys (same kind: `1` is not `"1"`), same values, same order |
| `set`/`frozenset` | `Set` | same items, any order |
| `bytes`/`bytearray` | `Uint8Array`/`Buffer` | same bytes |
| aware `datetime` | `Date` | same instant to the microsecond |
| raised exception | thrown error | same name by default, with optional exact message comparison |

A JavaScript `Map` and a plain object with the same entries both equal a Python `dict`: each is a
faithful port (a dict with non-text keys can only become a `Map`). They are not the same for
JavaScript callers (`m.a` is `undefined` on a Map, and `JSON.stringify` writes a Map as `{}`);
`omnic verify` compares contents, so check such callers yourself.

Each observed mapping entry is matched at most once, including keys that are equivalent
under Unicode normalization or indistinguishable as observed NaNs. With ignored key
order or unordered collections, ambiguous matches require a complete one-to-one pairing;
opaque keys leave the mapping incomplete rather than inventing missing keys.

Representation limit, stated once: JavaScript cannot tell `5` from `5.0`, so Python `int 5`,
Python `float 5.0` and JavaScript `5` all compare equal. Python `5` vs Python `5.0` is never
compared, because only one side is Python.

Everything else is a difference: `None` vs `undefined`, `tuple` vs `Array`, a missing key vs a key
holding `null`, a value vs a thrown error, different error names, a dict whose keys came out in a
different order.

## The contract: explicit opt-outs

A contract is a JSON file. Without one the rules above apply. Each rule is written by the user
and printed in the report, so a reader sees what was allowed.

```json
{
  "rules": ["null_undefined_equal", "key_order_ignored"],
  "float_tolerance": {"absolute": 1e-9, "relative": 0},
  "error_kinds": {"ValueError": "RangeError", "KeyError": "TypeError"},
  "functions": {"parse_total": {"rules": ["missing_equals_null"]}}
}
```

| Rule | Effect |
| --- | --- |
| `int_float_equal` | a whole float equals the same integer (only matters for languages that keep them apart) |
| `float_tolerance` | floats equal within the stated absolute or relative tolerance |
| `negative_zero_equal` | `-0` equals `0` |
| `bigint_number_equal` | an integer equals a float holding a value it rounds to (accepts JavaScript's rounding of big integers: use with care) |
| `null_undefined_equal` | `None`, `null` and `undefined` are equal |
| `missing_equals_null` | a missing key equals a key holding `None`/`null`/`undefined` |
| `key_order_ignored` | mappings with the same entries in another order are equal |
| `sequence_kinds_equal` | `tuple` equals `Array`/`list` with the same items |
| `collection_kinds_equal` | a `set` equals a sequence with the same items, in any order |
| `unicode_nfc_equal` | text equal after Unicode NFC normalisation |
| `error_messages_exact` | also require exact exception message text, including when names are mapped |
| `error_kinds_mapped` | thrown errors are equal when their names match through `error_kinds` (`"*": "*"` means any error equals any error) |
| `instant_equal` | naive date-times and dates equal an instant when read as UTC |
| `decimal_number_equal` | an exact `decimal` equals a float or string whose shortest text has the same decimal value |
| `async_equal` | an awaited result equals the same plain result |

The rule names are shared with the semantic catalogue in [docs/semantics](semantics/README.md),
which uses the same names to say how each known trap should be treated.

## Inputs

`--inputs FILE` is a JSON Lines file: one input per line.

```json
{"function": "order_total", "args": [{"items": [{"price": 10.5, "qty": 2}], "coupon": null}]}
```

`args` are positional arguments in plain JSON, plus a few tagged forms for values JSON cannot
hold: `{"$v": "nan"}`, `{"$v": "inf"}`, `{"$v": "-inf"}`, `{"$v": "-0"}`, `{"$v": "undefined"}`,
`{"$v": "int", "digits": "9007199254740993"}`, `{"$v": "bigint", "digits": "..."}`,
`{"$v": "decimal", "text": "1.10"}`, `{"$v": "tuple", "items": [...]}`,
`{"$v": "map", "entries": [[key, value], ...]}`. A JSON number without a fraction or exponent is
a Python `int` and a JavaScript `number`; above 2**53 it cannot reach JavaScript exactly, so that
input is reported as incomplete. For very large exact integers that exceed the runtime's
JSON integer-text limit, use the tagged `bigint` form rather than a raw number.

`--generate N` adds N inputs per function, made by changing one or two parts of the given inputs:
text becomes empty, blank, padded, upper-case, or gains invisible characters, decomposed accents or
emoji; numbers become `0`, `-1`, halves, `-0`, NaN, infinity, large values (up to 2**53 - 1); lists
become empty, reversed or get a repeated item; keys are removed. A value keeps its kind (a number
stays a number), so generated inputs stay inside the shapes your inputs show; add `null` or other
shapes to the inputs file yourself. `--seed S` makes the generation repeatable.

## Records and replay

Results go to `--out DIR` (default `omnic-verify`):

- `findings.json`: one entry per difference, with the reported input (in the tagged form above, so
  nothing is rounded), both observed results, where in the result they differ, and a replay
  command;
- `summary.json`: the outcome, counts, the contract used, and every incomplete item;
- `report.html`: one self-contained page (no network) to filter findings, inspect one, and copy
  its replay command.

Shrinking is off by default for `--inputs`. Pass `--max-shrink N` with a positive
number of attempts per finding to enable it. Shrinking keeps a finding's difference (same place, same reason) while making the input smaller,
so a shrunk input can land on another bug with the same symptom. Shrinking never lands on
an input another finding already holds, and `original_input` always keeps the input that first showed the difference.

Each shrink attempt loads fresh workers and repeats only the calls before the original
failing input, in the original order. Earlier shrink attempts and calls after the original
failure cannot alter these workers' module state. Shrinking stops after its candidate budget
or before it would repeat more than 3,000 earlier calls for the report, keeping the best
observed input so far. Omit the option or pass `--max-shrink 0` to skip attempts.

`omnic verify --replay DIR/findings.json --finding ID` repeats the recorded earlier calls and
then the selected input. It exits 7 while the difference is still there, 0 once both sides
match. Format 3 saves the history once for all findings and uses the recorded timeout unless
you pass a different one. Older records have no call history and replay just the selected
input. Fresh processes do not reset files, databases or other external state. Replay and
shrinking can repeat side effects, and nondeterministic code may still give different results.

To share a replay, keep the two source files and the output directory in the same relative
layout. For example, copy the project including `omnic-verify/` and run the following command from
the new project root.

```powershell
omnic verify --replay omnic-verify/findings.json --finding F1
```

Formats 2 and 3 resolve source paths relative to `findings.json`, even when the original checkout
still exists. Only replay records and code you trust. The report does not bundle source code
or dependencies. If the original `--out` was absolute, update the path after `--replay` in
the copied command. Older format 1 records and sources on a different Windows drive from
the report use absolute paths. Regenerate those reports on the same drive as the sources
before moving the project.

## Self-check

`omnic verify --self-test` runs built-in pairs with known differences (including ones a JSON round
trip hides: NaN vs `null`, `-0`, big integers, `undefined` keys) and fails unless every one is
found and every matching control passes. The comparison rules are also run against the semantic
catalogue: `python dev.py semantics --verify`.
