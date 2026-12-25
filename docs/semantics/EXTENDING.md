# Adding a language

How the catalogue grows from Python vs JavaScript/TypeScript to Rust, Go, C/C++, Java and C#
without being rebuilt, and what each new language's *observer* must capture.

The observer is the same idea the verifier in [STRATEGY.md](../STRATEGY.md) needs: a small
program, one per language, that runs code in the real runtime and prints the result in a form
that cannot hide a difference. The catalogue is where observers are proven before the verifier
relies on them.

## What stays the same

- **Cases are data.** A case file in `evaluation/semantics/cases/` holds one `[[case]]` table per
  trap. Each language a case covers has two keys: `<language>` (the code) and
  `<language>_result` (what the runtime gives). Adding Rust to an existing case means adding
  `rust = '''...'''` and `rust_result = "..."`; nothing else in the case changes.
- **The contract vocabulary** (`real_difference`, `int_float_equal`, `key_order_ignored`, ...)
  names *kinds* of difference, not language pairs. A new language reuses it; a new rule is added
  only for a difference no existing rule describes (for example `width_overflow_equal` is not a
  rule, and should not become one: overflow is a real difference).
- **The runner** (`run_probes.py`) loops over the languages in `OBSERVERS`, sends each observer
  only the cases that have code for it, and compares text. It does not parse results and has no
  rule about any language's values.
- **The checks** stay: every recorded result is re-run, look-alike values must print
  differently (the self-test), and a corrupted record must be caught.

## What a new language needs

1. **An observer** in `evaluation/semantics/observers/`. Protocol:
   - stdin: a JSON list of `{"id": ..., "code": ...}`;
   - stdout: `{"runtime": {"version": ..., "unicode": ...}, "results": [{"id": ..., "result": ...}]}`, ASCII only;
   - each case runs in a fresh scope; a snippet that assigns `result` at the start of a line is a
     statement block, anything else is one expression;
   - an error is a result (`raises <Name>`, `throws <Name>`, `panics <message kind>`), never a crash
     of the observer;
   - console output from the snippet is discarded so it cannot be mistaken for a result.
2. **One entry in `OBSERVERS`** (display name and command) and one in `RECORDED_VERSIONS`.
3. **Two small places in the runner that still name languages**, to generalise when the third
   language arrives: `runtime_line()` (the "Python 3.14 and Node.js 24" sentence) and the
   sentence on each category page that explains the result format. The TOP-30 table's last column
   also assumes JavaScript or TypeScript.
4. **Compiled languages** (Rust, Go, C/C++, Java, C#) cannot run one snippet per process
   cheaply. The observer should wrap all snippets of a run into one program (one function per
   case), compile once, and run each case behind a guard that turns a failure into a result:
   `catch_unwind` in Rust, `recover` in Go, `try/catch` in Java and C#. C and C++ have no such
   guard for crashes and undefined behaviour, so each C case runs in its own process with
   `-fsanitize=undefined,address`; a sanitizer report or a signal is the result.
5. **The build settings are part of the result.** Rust debug and release builds differ on
   integer overflow; C results depend on compiler, flags and target; C# on the
   `CheckForOverflowUnderflow` setting. The observer reports them in `runtime`, and the recorded
   result is valid only for those settings.

## What each observer must capture

Status: **not verified here.** No observer for these languages exists yet, so none of the points
below is runtime-checked by this catalogue. They come from the languages' documentation and are
the checklist each observer must pass before its first case is recorded. When an observer is
built, each point becomes at least one case.

The rule behind every line: print the value **with its exact type** and in a **lossless** form.
`3` must not look the same as `3.0`, `3u8`, `3i64` or `Some(3)`.

### All five

| Must capture | Why it matters |
| --- | --- |
| The exact static type, including width and signedness (`i32`, `u64`, `usize`, `long`, `Integer`) | The same digits in different widths behave differently on the next operation. |
| Integer overflow outcome: wraps, panics/throws, or undefined | Python never overflows; JavaScript loses precision; these languages do one of three other things. |
| Division and remainder of negative numbers, and division by zero | All five truncate toward zero like JavaScript `Math.trunc`, unlike Python's `//`; division by zero is a panic, exception or undefined behaviour, not `Infinity`. |
| Floats as the shortest text that reads back to the same bits, plus `-0.0` and NaN bits | Default float printing differs by language and version and can hide a difference. |
| Text as code points with their encoding: UTF-8 bytes (Rust, Go, C) or UTF-16 units (Java, C#) | Length, indexing and slicing count different things; Go strings and C `char*` may hold invalid UTF-8, Java and C# strings may hold lone surrogates. |
| Map iteration order, or "unordered" | Go randomises map order on purpose; Rust `HashMap` is seeded randomly; the observer must sort or say so, never print one run's order as the answer. |
| Absence: `null`, `nil`, `None`, `Option::None`, empty | Go has nil vs empty slices (JSON `null` vs `[]`); Java and C# have `null` and boxed values; Rust has `Option`. |
| Errors as values versus errors as exceptions or panics | Go returns `(value, err)`: both must be captured. Rust `Result::Err` is a value, a panic is not. |
| Sort stability | Go `sort.Sort`, C# `Array.Sort` and C `qsort` are not stable; Python and JavaScript sorts are. |

### Per language

- **Rust**: `{:?}` output plus `std::any::type_name`; build profile (debug panics on overflow,
  release wraps unless `overflow-checks` is set); `String::len` is bytes; `char` is a Unicode
  scalar value; `f64` `{:?}` shows `-0.0`; `HashMap` order random; `BTreeMap` sorted;
  `sort` stable, `sort_unstable` not; `div_euclid` and `rem_euclid` exist and match Python for
  integers.
- **Go**: `%#v` plus `%T`; `int` is 64-bit on 64-bit targets, 32-bit elsewhere (record `GOARCH`);
  overflow wraps silently; `len(s)` is bytes, `range s` gives runes, invalid bytes become
  U+FFFD only when decoded; map order randomised; nil slice vs empty slice; `time.Time`
  values with a monotonic reading are not `==` comparable (use `Equal`); goroutine scheduling
  order is not a result.
- **C/C++**: compiler, version, flags, target and `sizeof` of `int`/`long`/`size_t` in `runtime`;
  signed overflow, shifts past the width and many conversions are undefined behaviour, so the
  result of such a case is "undefined", not whatever one build printed; `char` signedness is
  implementation-defined; `printf("%.17g")` for doubles; `wchar_t` is 16-bit on Windows and
  32-bit on Linux.
- **Java**: boxed vs primitive (`Integer` `==` compares identity outside the small-value cache);
  `int` and `long` wrap; `/` by zero throws `ArithmeticException` for integers only;
  `Double.toString` changed to shortest form in JDK 19, so record the JDK version;
  `BigDecimal.equals` compares scale (`2.0` is not equal to `2.00`) while `compareTo` does not;
  `String.length` counts UTF-16 units; `HashMap` order unspecified, `LinkedHashMap` insertion,
  `TreeMap` sorted.
- **C#**: `decimal` keeps scale (`1.0m` and `1.00m` print differently but are equal);
  `checked`/`unchecked` and the project overflow setting decide wrap vs `OverflowException`;
  `DateTime.Kind` (Utc, Local, Unspecified) changes conversions; `DateTimeOffset` carries the
  offset; `string.Length` counts UTF-16 units; `Array.Sort` unstable, LINQ `OrderBy` stable;
  `Dictionary` order is not guaranteed.

## TypeScript

TypeScript is already a third language here. Its observer is the JavaScript observer with
Node 24's built-in type stripping (`stripTypeScriptTypes` from `node:module`). Two limits follow:

- Only *erasable* syntax runs. `enum`, `namespace` with values and parameter properties are
  rejected (`throws SyntaxError`, see [`typescript.enum-not-runnable`](typescript.md#typescriptenum-not-runnable)).
- Types are removed, not checked. A case shows what the program does at run time, which is the
  point: an annotation or a cast never converts a value
  ([`typescript.cast-is-not-conversion`](typescript.md#typescriptcast-is-not-conversion)).
  Type errors that `tsc` would report are out of scope for this catalogue.

## Order of work for a new language

1. Write the observer and make the self-test pass with that language's look-alikes
   (`3` vs `3.0` vs `"3"`, `-0.0` vs `0.0`, empty vs absent).
2. Add the language to existing cases where the trap applies, predicting each result before
   running it; a wrong prediction is fixed in the case, never by writing runtime output back.
3. Add the language's own traps (the checklist above) as new cases.
4. Generalise the two runner sentences listed in "What a new language needs".
