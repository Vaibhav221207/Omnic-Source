# Command-line interface for tools

This is the stable interface that Omnic Studio uses, and that other editors or
scripts may use. It consists of exit codes and three JSON forms:

| Command | Schema | Use |
| --- | --- | --- |
| `omnic doctor --json` | `omnic.doctor/1` | Which languages exist and whether their runtimes are installed. |
| `omnic inspect FILE --json` | `omnic.inspect/1` | Statements, choices, reasons, problems. Runs nothing. |
| `omnic run FILE --events` | `omnic.run/1` | Progress of a run, one JSON object per line. |

All JSON is ASCII-only (other characters are `\u` escaped), so it survives any
console encoding.

## Versioning

The number after the slash is the interface version, currently **1**, also
reported as `interface_version` by `doctor`. It increases only when a field is
removed or changes meaning. New fields may be added without a new version, so
readers must ignore fields they do not know.

A reader should check the schema name and refuse a version it does not know,
with a message that tells the user to update. Omnic Studio does this.

## Exit codes

| Code | Meaning | `run` | `inspect` | `doctor` | `verify` |
| --- | --- | --- | --- | --- | --- |
| 0 | Success / runnable / all runtimes present / no difference in the inputs tried | yes | yes | yes | yes |
| 1 | A block failed while running | yes | | | |
| 2 | Wrong usage, or the file could not be read | yes | yes | yes | yes |
| 3 | Syntax errors or unresolved languages; nothing ran | yes | yes | | |
| 4 | A needed runtime is missing or too old; nothing ran | yes | yes | yes | yes |
| 5 | A block exceeded the time limit | yes | | | |
| 6 | A worker crashed or sent an invalid reply | yes | | | yes |
| 7 | `verify`: the two sides behave differently on at least one input | | | | yes |
| 8 | `verify`: incomplete; nothing different found, but not everything could be compared | | | | yes |
| 130 | Interrupted or stopped on request | yes | | | yes |

`verify --json` prints its summary (the same object as `summary.json`, plus `files`); the
records it writes are described in [VERIFY.md](VERIFY.md).

`inspect --json` prints a full report for codes 0, 3, and 4.

## Options that matter to tools

| Option | Commands | Meaning |
| --- | --- | --- |
| `--stdin` | `inspect` | Read the program text from standard input. `FILE` is used only as its name. Lets an editor inspect unsaved text. |
| `--offline` | `inspect`, `run` | Never use a classifier. Editors should pass this for automatic inspection. |
| `--permissive` | `inspect`, `run` | Guess unresolved languages and report them as warnings. |
| `--no-predict` | `inspect`, `run` | Do not predict languages from nearby code. |
| `--timeout SECONDS` | `run` | Per-block time limit. 0 means no limit. |
| `--control-stdin` | `run` | Stop the run when standard input closes or a line containing `stop` arrives. The runner ends its workers and exits with 130. |

To stop a run from another program, start it with `--control-stdin`, keep its
standard input open, and write `stop` followed by a newline. Killing the runner
also ends its workers on Windows, but then it cannot report anything.

## Language objects

Used by `doctor` and `inspect` in their `languages` list.

| Field | Type | Meaning |
| --- | --- | --- |
| `name` | text | Canonical name, such as `python`. |
| `display_name` | text | Name for people, such as `Python`. |
| `aliases` | list of text | Other accepted names. |
| `header` | text | A ready-to-insert header, such as `[python]`. |
| `tag` | text or null | A ready-to-append tag, such as `# py`. Null for header-only languages. |
| `requirements` | text | What must be installed. |
| `persistent_state` | boolean | Whether variables survive between blocks. |
| `needs_build` | boolean | Whether blocks are compiled before running. |
| `detectable` | boolean | Whether the language takes part in detection for unlabelled lines. False for header-only languages (C). Added in 0.2. |
| `available` | boolean | Whether the runtime was found and is new enough. |
| `version`, `executable` | text or null | What was found. |
| `problem`, `hint` | text or null | What is wrong and what to do, when not available. |

An editor should take header and tag spellings from here rather than hard-code
them.

## `omnic.doctor/1`

```json
{
  "schema": "omnic.doctor/1",
  "omnic_version": "0.8.0",
  "interface_version": 1,
  "platform": "Windows 11",
  "ok": true,
  "all_available": true,
  "languages": [ { "name": "python", "...": "..." } ]
}
```

`ok` is true when the runtimes every file may need are present: those of the
detectable languages. `all_available` (added in 0.2) is true only when every
runtime, including header-only languages' compilers, is present. `doctor`
exits with 0 when `ok` is true.

## `omnic.inspect/1`

Top level:

| Field | Type | Meaning |
| --- | --- | --- |
| `schema`, `omnic_version` | text | |
| `file` | text | The name given on the command line. |
| `mode` | `"strict"` or `"permissive"` | |
| `runnable` | boolean | True when there are no error problems. |
| `line_count` | number | Lines in the file. |
| `languages` | list | Language objects, as above. |
| `headers` | list | `{line, alias, language, known}`. `language` is null for `[auto]` and unknown headers. |
| `tags` | list | `{line, language, column, end_column}`, columns 1-based. |
| `statements` | list | See below. |
| `blocks` | list | `{index, language, start_line, end_line, statements}`: what would be sent to workers. |
| `problems` | list | See below. |

All line numbers are 1-based lines of the original file.

Statement:

| Field | Type | Meaning |
| --- | --- | --- |
| `index` | number | Position in `statements`. |
| `start_line`, `end_line` | number | Inclusive range. |
| `region` | `"header"` or `"auto"` | |
| `header_line`, `tag_line` | number or null | Where the explicit choice was made. |
| `language` | text or null | The chosen language. Null when unresolved or invalid. |
| `method` | text or null | `header`, `tag`, `syntax`, `names`, `pattern`, `equivalent` (same effect in every candidate language; added in 0.2), `failure` (the other candidates would certainly fail; added in 0.5), `classifier`, `predicted` (added in 0.5), or `guess`. Readers should show an unknown method as plain text. |
| `status` | text | `resolved`, `unresolved`, `guessed` (permissive only), or `error` (invalid code). |
| `explicit` | boolean | True for `header` and `tag`. |
| `candidates` | list | For statements under a header, one per language; for unlabelled statements, one per detectable language: `{language, syntax, message, possible, evidence}`. `syntax` is `ok`, `error`, or `unchecked`. `possible` is false once local evidence has ruled the language out. `evidence` is a list of `{strength, reason}` with strength `strong` or `hint`. |
| `reasons` | list of text | Why this choice was made, or why none could be. |
| `hints`, `notes` | list of text | Style hints and differences in meaning, for unresolved and guessed statements. |
| `classifier_confidence` | number or null | Set only when a classifier was asked. It is the classifier's own figure, not a measured accuracy. |
| `excerpt` | text | First line of the statement, trimmed. |

There is deliberately no numeric confidence for local detection. Local evidence
is a set of rules; a number would look like a measured probability.

Problem:

| Field | Type | Meaning |
| --- | --- | --- |
| `kind` | text | `syntax`, `header`, `tag`, `unresolved`, `runtime`, `guess`, `predicted`, or `value` (added in 0.8). Readers should show an unknown kind as plain text. |
| `severity` | `"error"`, `"warning"`, or `"info"` | `guess` is a warning. `predicted` (added in 0.5) is `info`: a note that never stops a run. `value` (added in 0.8) is a warning that never stops a run: the line runs, but a value in it may not be what was meant (a whole number too big for a JavaScript number). |
| `message` | text | One sentence for people. |
| `line`, `end_line` | number | |
| `column` | number or null | 1-based, when the parser gave one. |
| `statement` | number or null | Index into `statements`. |
| `details` | list of text | Supporting lines, such as each parser's message. |

## `omnic.run/1`

One JSON object per line on standard output. Program output is carried inside
`output` events, so nothing else is printed there.

| Event | Fields | When |
| --- | --- | --- |
| `start` | `schema`, `omnic_version`, `file`, `mode`, `blocks`, `warnings` (problems), `notices` (info problems, such as predictions; added in 0.5) | The plan is runnable and the run begins. |
| `not_runnable` | `schema`, `omnic_version`, `file`, `problems` | Instead of `start`, when nothing will run. |
| `block_start` | `index`, `language`, `start_line`, `end_line` | Before each block. |
| `output` | `index`, `language`, `stream` (`stdout` or `stderr`), `text` | As the program prints. `text` may be part of a line or several lines. `index` is null (since 0.6) when the output is not from the running block, for example a server answering a request. |
| `serving` | `languages` | Since 0.6. The last block has ended but the named runtimes still have work to do, such as a server. The run continues until that work ends or the run is stopped. |
| `block_end` | `index`, `ok`, `seconds` | After each block. |
| `error` | `kind`, `language`, `index`, `file`, `line`, `column`, `message`, `trace` | The first failure. `kind` is `runtime`, `shared`, `exit`, `timeout`, `interrupted`, `crash`, or `protocol`. `trace` is a list of `{line, function}`, outermost first. |
| `end` | `exit_code`, `ok` | Always last. |

Example:

```json
{"event": "start", "schema": "omnic.run/1", "omnic_version": "0.8.0", "file": "hello.poly", "mode": "strict", "blocks": 2, "warnings": []}
{"event": "block_start", "index": 0, "language": "python", "start_line": 2, "end_line": 3}
{"event": "output", "index": 0, "language": "python", "stream": "stdout", "text": "py 2\n"}
{"event": "block_end", "index": 0, "ok": true, "seconds": 0.004}
{"event": "end", "exit_code": 0, "ok": true}
```

Messages about wrong usage (exit code 2) go to standard error as plain text.

## The classifier command protocol

See [PRIVACY.md](PRIVACY.md) for when this is used. For each undecided
statement Omnic starts the command, without a shell, and writes one JSON object
to its standard input:

```json
{
  "schema": "omnic.classify/1",
  "statement": "shared[\"count\"] = 7 // 2",
  "line": 2,
  "candidates": ["python", "javascript"],
  "before": [{"text": "print(\"before\")", "language": "python"}],
  "after": [{"text": "console.log(\"after\");", "language": "javascript"}]
}
```

The command must print one JSON object and exit with code 0 within 30 seconds:

```json
{"language": "python", "confidence": 0.93}
```

`language` must be one of the candidates and `confidence` a number from 0 to 1.
Answers below 0.8 are not accepted. Any failure leaves the statement
unresolved.
