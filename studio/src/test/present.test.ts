/** How reports become labels, hovers, diagnostics, quick fixes, and output. */
import * as assert from "node:assert/strict";
import { test } from "node:test";
import { InspectReport, RunEvent } from "../model";
import * as present from "../present";
import { makeCli } from "./support";

const PROGRAM = [
  "[python]", //                    1
  "x = 1", //                       2
  "[auto]", //                      3
  'console.log("a");', //           4
  "const local = 7;", //            5
  'shared["answer"] = local', //    6
  'shared["count"] = 7 // 2', //    7
  "value = = 3", //                 8
  "",
].join("\n");

let cached: InspectReport | undefined;
async function report(): Promise<InspectReport> {
  cached ??= await makeCli().inspect(PROGRAM, "sample.poly");
  return cached;
}

test("labels say the language and how it was chosen, in words", async () => {
  const labels = present.markers(await report()).map((marker) => [marker.startLine, marker.kind, marker.label]);
  assert.deepEqual(labels, [
    [2, "language", "Python · header"],
    [4, "language", "JavaScript · inferred from names"],
    [5, "language", "JavaScript · inferred from syntax"],
    // Plain variables cross between languages, so `local` no longer proves the
    // language; the line does the same thing in either and joins its neighbour.
    [6, "language", "JavaScript · same in every language"],
    [7, "unresolved", "needs a language"],
    [8, "error", "not valid code"],
  ]);
});

test("statementAtLine finds the statement under the cursor", async () => {
  const data = await report();
  assert.equal(present.statementAtLine(data, 6)?.language, "javascript");
  assert.equal(present.statementAtLine(data, 3), undefined);
});

test("hover explains the choice and never shows a probability", async () => {
  const data = await report();
  const inferred = present.hoverMarkdown(data.statements[3], data.languages);
  assert.match(inferred, /JavaScript · same in every language/);
  assert.match(inferred, /`local` is used by the JavaScript code on line 5/);
  assert.match(inferred, /Python: valid syntax, ruled out by local evidence/);
  assert.match(inferred, /not a probability/);
  assert.doesNotMatch(inferred, /\d+%|confidence/i);

  const undecided = present.hoverMarkdown(data.statements[4], data.languages);
  assert.match(undecided, /language not decided/);
  assert.match(undecided, /floor division/);
  assert.match(undecided, /starts a comment/);

  const explicit = present.hoverMarkdown(data.statements[0], data.languages);
  assert.match(explicit, /Python · header/);
  assert.doesNotMatch(explicit, /not a probability/);
});

test("diagnostics carry original lines and details", async () => {
  const items = present.diagnostics(await report());
  assert.deepEqual(items.map((item) => [item.code, item.startLine, item.severity]), [
    ["unresolved", 7, "error"],
    ["syntax", 8, "error"],
  ]);
  assert.match(items[0].message, /could be Python or JavaScript/);
  assert.match(items[1].message, /Python:/);
  assert.match(items[1].message, /JavaScript:/);
});

test("quick fixes offer a tag and a header for each candidate, using the runner's own spelling", async () => {
  const data = await report();
  const fixes = present.quickFixes(data, data.problems[0]);
  assert.deepEqual(fixes.map((fix) => [fix.title, fix.edit]), [
    ["Mark as Python with the tag `# py`", { kind: "append", line: 7, text: "  # py" }],
    ["Mark as JavaScript with the tag `// js`", { kind: "append", line: 7, text: "  // js" }],
    ["Insert a [python] header above line 7", { kind: "insertAbove", line: 7, text: "[python]" }],
    ["Insert a [javascript] header above line 7", { kind: "insertAbove", line: 7, text: "[javascript]" }],
  ]);
  assert.deepEqual(present.quickFixes(data, data.problems[1]), []);
});

test("applying the tag quick fix resolves the statement", async () => {
  const lines = PROGRAM.split("\n");
  lines[6] += "  # py";
  lines.splice(7, 1); // drop the broken line
  const fixed = await makeCli().inspect(lines.join("\n"), "sample.poly");
  assert.equal(fixed.runnable, true);
  assert.equal(fixed.statements[4].method, "tag");
});

test("summary text", async () => {
  const data = await report();
  assert.equal(present.summary(data), "2 problems");
  const ready = await makeCli().inspect("[python]\nx = 1\n", "ok.poly");
  assert.equal(present.summary(ready), "ready");
  const one = await makeCli().inspect('shared["same"] = shared["a"] == 1\n', "one.poly");
  assert.equal(present.summary(one), "1 statement needs a language");
  const guessed = await makeCli().inspect('shared["same"] = shared["a"] == 1\n', "one.poly", { permissive: true });
  assert.equal(present.summary(guessed), "1 guessed");
  assert.equal(present.markers(guessed)[0].kind, "guessed");
  assert.equal(present.markers(guessed)[0].label, "Python · guessed (permissive)");
});

test("a statement with the same effect everywhere gets a plain label, not a warning", async () => {
  const report = await makeCli().inspect('print("x")\nshared["limit"] = 10\n', "same.poly");
  assert.equal(report.runnable, true);
  const marker = present.markers(report)[1];
  assert.equal(marker.kind, "language");
  assert.equal(marker.label, "Python · same in every language");
  assert.match(present.hoverMarkdown(report.statements[1], report.languages), /makes no difference/);
});

test("missing runtimes are explained with the runner's own words", async () => {
  const data = await makeCli({ OMNIC_NODE: "definitely-not-node-xyz" }).inspect("[python]\nx = 1\n", "x.poly");
  const text = present.missingRuntimeText(data.languages);
  assert.ok(text);
  assert.match(text, /JavaScript is not available/);
  assert.match(text, /nodejs\.org/);
  assert.match(text, /Needs: Node\.js 20 or newer/);
  assert.equal(present.missingRuntimeText((await report()).languages), undefined);
});

test("doctor text lists every language", async () => {
  const text = present.doctorText(await makeCli().doctor());
  assert.match(text, /\[ok\]\s+Python/);
  assert.match(text, /\[ok\]\s+JavaScript/);
  assert.match(text, /All supported runtimes are available/);
});

test("output lines are labelled per line and partial lines are held back", () => {
  const formatter = new present.OutputFormatter();
  const feed = (event: RunEvent) => formatter.format(event);
  assert.deepEqual(feed({ event: "start", schema: "omnic.run/1", file: "a.poly", mode: "strict", blocks: 2, warnings: [] }), [
    "Running a.poly (strict mode, 2 blocks)",
  ]);
  assert.deepEqual(feed({ event: "block_start", index: 0, language: "python", start_line: 1, end_line: 2 }), []);
  assert.deepEqual(feed({ event: "output", index: 0, language: "python", stream: "stdout", text: "one\ntw" }), ["[python] one"]);
  assert.deepEqual(feed({ event: "output", index: 0, language: "python", stream: "stdout", text: "o\n" }), ["[python] two"]);
  assert.deepEqual(feed({ event: "output", index: 0, language: "python", stream: "stderr", text: "warn" }), []);
  assert.deepEqual(feed({ event: "block_end", index: 0, ok: true, seconds: 0.1 }), ["[python] (stderr) warn"]);
  assert.deepEqual(
    feed({
      event: "error", kind: "runtime", language: "javascript", index: 1, file: "a.poly", line: 9, column: null,
      message: "TypeError: nope", trace: [{ line: 12, function: "" }, { line: 9, function: "f" }],
    }),
    ["[javascript] error at line 9: TypeError: nope", "    line 12", "    line 9 in f"]
  );
  assert.deepEqual(feed({ event: "end", exit_code: 1, ok: false }), ["Stopped with exit code 1."]);
});

test("a refused program is explained in the output", () => {
  const lines = new present.OutputFormatter().format({
    event: "not_runnable",
    schema: "omnic.run/1",
    file: "a.poly",
    problems: [{ kind: "unresolved", severity: "error", message: "Line 1 could be Python or JavaScript.", line: 1, end_line: 1, column: null, statement: 0, details: ["valid as both"] }],
  });
  assert.deepEqual(lines, ["Not run: a.poly", "error: line 1: Line 1 could be Python or JavaScript.", "    - valid as both", "Nothing was run."]);
});

test("terminal colours keep the text and mark languages, errors, and the result", () => {
  const strip = (text: string) => text.replace(/\x1b\[\d+m/g, "");
  const lines = [
    "[python] Python produced 10",
    "[javascript] (stderr) careful",
    "[javascript] error at line 9: TypeError: nope",
    "Finished.",
    "Stopped with exit code 1.",
    "Running a.poly (strict mode, 2 blocks)",
    "plain text",
  ];
  for (const line of lines) {
    assert.equal(strip(present.colorize(line)), line);
  }
  assert.ok(present.colorize(lines[0]).startsWith("\x1b[36m[python]"));
  assert.ok(present.colorize(lines[2]).includes("\x1b[31m error at line 9"));
  assert.ok(present.colorize(lines[3]).startsWith("\x1b[32m"));
  assert.ok(present.colorize(lines[4]).startsWith("\x1b[31m"));
  assert.equal(present.colorize(lines[6]), "plain text");
});

test("predicted lines are notes, labelled, explained, and fixable", async () => {
  const report = await makeCli().inspect('print("a")\nshared["half"] = 9 // 2\nprint("b")\n', "p.poly");
  assert.equal(report.runnable, true);
  assert.equal(present.markers(report)[1].label, "Python · predicted from nearby code");
  const items = present.diagnostics(report);
  assert.deepEqual(items.map((item) => [item.code, item.severity, item.startLine]), [["predicted", "info", 2]]);
  assert.match(present.hoverMarkdown(report.statements[1], report.languages), /not a certainty/);
  assert.equal(present.summary(report), "ready · 1 predicted");
  const fixes = present.quickFixes(report, report.problems[0]);
  assert.ok(fixes.some((fix) => fix.title.includes("Mark as JavaScript")));
});

test("prediction can be switched off from the editor", async () => {
  const report = await makeCli().inspect('print("a")\nshared["half"] = 9 // 2\nprint("b")\n', "p.poly", { predict: false });
  assert.equal(report.runnable, false);
  assert.equal(report.problems[0].kind, "unresolved");
});

test("background output, the still-running note, and a stop are shown plainly", () => {
  const formatter = new present.OutputFormatter();
  assert.deepEqual(formatter.format({ event: "output", index: null, language: "javascript", stream: "stdout", text: "request /" }), []);
  assert.deepEqual(formatter.format({ event: "output", index: 0, language: "python", stream: "stdout", text: "py line\n" }), ["[python] py line"]);
  assert.deepEqual(formatter.format({ event: "output", index: null, language: "javascript", stream: "stdout", text: "\n" }), ["[javascript] request /"]);
  const serving = formatter.format({ event: "serving", languages: ["javascript"] });
  assert.match(serving[0], /Still running/);
  assert.deepEqual(
    formatter.format({ event: "error", kind: "interrupted", language: null, index: null, file: "a.poly", line: null, column: null, message: "Stopped on request.", trace: [] }),
    []
  );
  assert.deepEqual(formatter.format({ event: "end", exit_code: 130, ok: false }), ["Stopped."]);
});
