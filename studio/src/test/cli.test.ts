/** The extension-to-runner interface, exercised against the real command. */
import * as assert from "node:assert/strict";
import * as fs from "fs";
import * as path from "path";
import { test } from "node:test";
import { CliNotFound, OmnicCli, candidateCommands, splitCommandLine } from "../cli";
import { InterfaceError, RunEvent, parseInspectReport, parseRunEvent } from "../model";
import { EXAMPLES, PYTHON, STUDIO, makeCli, tempFolder, writeProgram } from "./support";

test("splitCommandLine honours quotes", () => {
  assert.deepEqual(splitCommandLine('python -m omnic'), ["python", "-m", "omnic"]);
  assert.deepEqual(splitCommandLine('"C:\\Program Files\\Py\\python.exe" -m omnic'), [
    "C:\\Program Files\\Py\\python.exe",
    "-m",
    "omnic",
  ]);
  assert.deepEqual(splitCommandLine("  "), []);
  assert.deepEqual(splitCommandLine("tool ''"), ["tool", ""]);
});

test("candidateCommands: a configured command is the only candidate", () => {
  assert.deepEqual(candidateCommands("py -3.12 -m omnic", "win32"), [
    { program: "py", args: ["-3.12", "-m", "omnic"] },
  ]);
});

test("candidateCommands: defaults per platform", () => {
  assert.deepEqual(candidateCommands("", "win32").map((c) => c.program), ["omnic", "py", "python"]);
  assert.deepEqual(candidateCommands("", "linux").map((c) => c.program), ["omnic", "python", "python3"]);
});

test("candidateCommands: the bundled runner comes first, then installed ones", () => {
  const runner = "C:\\ext\\runner\\run_omnic.py";
  assert.deepEqual(candidateCommands("", "win32", runner).slice(0, 3), [
    { program: "py", args: ["-3", runner] },
    { program: "python", args: [runner] },
    { program: "omnic", args: [] },
  ]);
  assert.deepEqual(candidateCommands("", "win32", runner, "C:\\venv\\Scripts\\python.exe")[0], {
    program: "C:\\venv\\Scripts\\python.exe",
    args: [runner],
  });
  // An explicit command still wins over everything.
  assert.deepEqual(candidateCommands("omnic", "win32", runner), [{ program: "omnic", args: [] }]);
});

test("the bundled runner works with no installation and no PYTHONPATH", async () => {
  const folder = tempFolder();
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const bundle = require(path.join(STUDIO, "scripts", "bundle-runner.js"));
  bundle.main(path.join(folder, "runner"));
  const env = { ...process.env };
  delete env.PYTHONPATH;
  const cli = new OmnicCli(() => ({
    configured: "",
    python: PYTHON,
    bundledRunner: path.join(folder, "runner", "run_omnic.py"),
    env,
  }));
  const located = await cli.locate();
  assert.deepEqual(located.command.args, [path.join(folder, "runner", "run_omnic.py")]);
  const manifest = JSON.parse(fs.readFileSync(path.join(STUDIO, "package.json"), "utf8"));
  assert.equal(located.version, manifest.version);
  const report = await cli.inspect('print("from the bundled runner")\n', "b.poly");
  assert.equal(report.statements[0].language, "python");
  const events: RunEvent[] = [];
  const handle = await cli.run(path.join(EXAMPLES, "headerless.poly"), {}, (event) => events.push(event));
  assert.equal((await handle.done).exitCode, 0);
  assert.ok(events.some((event) => event.event === "output" && event.text.includes("AREA IS 28.27")));
  assert.equal(fs.existsSync(path.join(folder, "runner", "omnic", "__pycache__", "x")), false);
  fs.rmSync(folder, { recursive: true, force: true });
});

test("locate reports the same version as the extension", async () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(STUDIO, "package.json"), "utf8"));
  const located = await makeCli().locate();
  assert.equal(located.version, manifest.version);
});

test("a command that does not exist gives CliNotFound with setup advice", async () => {
  const cli = new OmnicCli(() => ({ configured: "definitely-not-omnic-xyz" }));
  await assert.rejects(cli.locate(), (error: unknown) => {
    assert.ok(error instanceof CliNotFound);
    assert.match(error.message, /definitely-not-omnic-xyz/);
    assert.match(error.message, /Python 3\.10 or newer/);
    assert.match(error.message, /omnic\.python/);
    return true;
  });
});

test("doctor lists languages with what the editor needs to explain them", async () => {
  const report = await makeCli().doctor();
  assert.equal(report.interface_version, 1);
  assert.deepEqual(report.languages.map((language) => language.name), ["python", "javascript", "c", "html", "css"]);
  for (const language of report.languages) {
    assert.equal(typeof language.display_name, "string");
    assert.equal(typeof language.requirements, "string");
    // Header-only languages (C) have no inline tag.
    assert.equal(typeof language.tag, ["python", "javascript"].includes(language.name) ? "string" : "object");
    assert.equal(typeof language.header, "string");
    assert.equal(language.available, true);
  }
});

test("doctor explains a missing runtime", async () => {
  const report = await makeCli({ OMNIC_NODE: "definitely-not-node-xyz" }).doctor();
  assert.equal(report.ok, false);
  const javascript = report.languages.find((language) => language.name === "javascript");
  assert.ok(javascript && !javascript.available);
  assert.ok(javascript.problem && javascript.hint);
});

test("inspect returns statements, tags, headers, and problems for unsaved text", async () => {
  const text = ['[python]', 'x = 1', '[auto]', 'console.log("a");', 'y = 5 // js', 'shared["count"] = 7 // 2', ''].join("\n");
  const report = await makeCli().inspect(text, "unsaved.poly");
  assert.equal(report.file, "unsaved.poly");
  assert.equal(report.runnable, false);
  assert.deepEqual(
    report.statements.map((s) => [s.start_line, s.language, s.method, s.status]),
    [
      [2, "python", "header", "resolved"],
      [4, "javascript", "names", "resolved"],
      [5, "javascript", "tag", "resolved"],
      [6, null, null, "unresolved"],
    ]
  );
  assert.deepEqual(report.headers.map((h) => h.line), [1, 3]);
  assert.equal(report.tags[0].line, 5);
  assert.equal(report.problems[0].kind, "unresolved");
  assert.equal(report.problems[0].statement, 3);
});

test("inspect never runs the program", async () => {
  const folder = tempFolder();
  const marker = path.join(folder, "marker.txt");
  const text = `[python]\nopen(${JSON.stringify(marker)}, "w").write("ran")\n[javascript]\nrequire("fs").writeFileSync(${JSON.stringify(marker)}, "ran");\n`;
  const report = await makeCli().inspect(text, path.join(folder, "side-effect.poly"));
  assert.equal(report.runnable, true);
  assert.equal(fs.existsSync(marker), false);
  fs.rmSync(folder, { recursive: true, force: true });
});

test("inspect still answers when a runtime is missing", async () => {
  const report = await makeCli({ OMNIC_NODE: "definitely-not-node-xyz" }).inspect('print("x")\n', "x.poly");
  assert.equal(report.runnable, false);
  assert.equal(report.problems[0].kind, "runtime");
});

test("automatic inspection is always offline", () => {
  // The editor passes --offline itself; this guards the argument list.
  const source = fs.readFileSync(path.join(STUDIO, "src", "cli.ts"), "utf8");
  assert.match(source, /\["inspect", fileName, "--json", "--stdin", "--offline"\]/);
});

test("run arguments", () => {
  assert.deepEqual(OmnicCli.runArguments("a.poly", {}), ["run", "a.poly", "--events", "--control-stdin"]);
  assert.deepEqual(OmnicCli.runArguments("a.poly", { predict: false }), ["run", "a.poly", "--events", "--control-stdin", "--no-predict"]);
  assert.deepEqual(
    OmnicCli.runArguments("a.poly", { permissive: true, timeoutSeconds: 5, extraArguments: ["--offline"] }),
    ["run", "a.poly", "--events", "--control-stdin", "--timeout", "5", "--permissive", "--offline"]
  );
  assert.deepEqual(OmnicCli.runArguments("a.poly", { timeoutSeconds: 0 }), ["run", "a.poly", "--events", "--control-stdin", "--timeout", "0"]);
});

async function runFile(file: string, options = {}): Promise<{ events: RunEvent[]; exitCode: number | null }> {
  const events: RunEvent[] = [];
  const handle = await makeCli().run(file, options, (event) => events.push(event));
  const result = await handle.done;
  return { events, exitCode: result.exitCode };
}

test("run streams labelled output and ends with exit code 0", async () => {
  const { events, exitCode } = await runFile(path.join(EXAMPLES, "hello.poly"));
  assert.equal(exitCode, 0);
  assert.deepEqual(
    events.map((event) => event.event),
    ["start", "block_start", "output", "block_end", "block_start", "output", "block_end", "block_start", "output", "block_end", "end"]
  );
  const outputs = events.filter((event) => event.event === "output");
  assert.deepEqual(
    outputs.map((event) => (event.event === "output" ? [event.language, event.text] : [])),
    [
      ["python", "Python produced 10\n"],
      ["javascript", "JavaScript changed it to 30\n"],
      ["python", "Python reads 30 [1, 2, 30]\n"],
    ]
  );
});

test("run reports an error with its original line", async () => {
  const { events, exitCode } = await runFile(path.join(EXAMPLES, "error-line.poly"));
  assert.equal(exitCode, 1);
  const error = events.find((event) => event.event === "error");
  assert.ok(error && error.event === "error");
  assert.equal(error.line, 5);
  assert.equal(error.language, "javascript");
  assert.match(error.message, /"free" is not a price/);
  assert.deepEqual(events[events.length - 1], { event: "end", exit_code: 1, ok: false });
});

test("run refuses an undecided program and runs nothing", async () => {
  const { events, exitCode } = await runFile(path.join(EXAMPLES, "needs-a-tag.poly"));
  assert.equal(exitCode, 3);
  assert.deepEqual(events.map((event) => event.event), ["not_runnable", "end"]);
});

test("stop ends a running program", async () => {
  const folder = tempFolder();
  const file = writeProgram(folder, "loop.poly", '[python]\nprint("started")\nwhile True:\n    pass\n');
  const events: RunEvent[] = [];
  let handleStop: (() => void) | undefined;
  const handle = await makeCli().run(file, { timeoutSeconds: 120 }, (event) => {
    events.push(event);
    if (event.event === "output" && handleStop) {
      handleStop();
    }
  });
  handleStop = handle.stop;
  if (events.some((event) => event.event === "output")) {
    handle.stop();
  }
  const result = await handle.done;
  assert.equal(result.exitCode, 130);
  fs.rmSync(folder, { recursive: true, force: true });
});

test("a report from a newer interface is refused with a clear message", () => {
  assert.throws(
    () => parseInspectReport({ schema: "omnic.inspect/2", languages: [], headers: [], tags: [], statements: [], blocks: [], problems: [] }),
    (error: unknown) => error instanceof InterfaceError && /understands omnic\.inspect\/1/.test(error.message)
  );
  assert.throws(() => parseInspectReport({ schema: "omnic.inspect/1" }), InterfaceError);
  assert.throws(() => parseInspectReport("nope"), InterfaceError);
});

test("parseRunEvent ignores lines that are not events", () => {
  assert.equal(parseRunEvent("not json"), undefined);
  assert.equal(parseRunEvent('{"event": "mystery"}'), undefined);
  assert.deepEqual(parseRunEvent('{"event": "end", "exit_code": 0, "ok": true}'), { event: "end", exit_code: 0, ok: true });
  assert.throws(() => parseRunEvent('{"event": "start", "schema": "omnic.run/9"}'), InterfaceError);
});
