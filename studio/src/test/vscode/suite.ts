/**
 * Checks that run inside a real VS Code window (see launch.ts).
 *
 * VS Code calls `run()` and treats a rejected promise as failure. Results are
 * also written to the file named by OMNIC_STUDIO_TEST_RESULT so the launcher
 * can print them.
 */
import * as assert from "assert";
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import type { StudioApi } from "../../extension";

type Check = [name: string, body: () => Promise<void>];

export async function run(): Promise<void> {
  const folder = vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
  assert.ok(folder, "the test workspace did not open");
  const marker = path.join(folder, "marker.txt");
  const open = async (name: string) => {
    const document = await vscode.workspace.openTextDocument(path.join(folder, name));
    await vscode.window.showTextDocument(document);
    return document;
  };
  const extension = vscode.extensions.getExtension<StudioApi>("omnic-local.omnic-studio");
  assert.ok(extension, "the extension is not installed in the test window");
  let api: StudioApi;

  const checks: Check[] = [
    [
      "opening a .poly file activates the extension and selects the poly language",
      async () => {
        const document = await open("hello.poly");
        assert.equal(document.languageId, "poly");
        api = await extension.activate();
        assert.ok(api);
      },
    ],
    [
      "with nothing installed but Python, the bundled runner is used",
      async () => {
        const command = await api.runnerCommand();
        assert.ok(command.some((part) => part.endsWith("run_omnic.py")), command.join(" "));
      },
    ],
    [
      "the Run button runs a file with no headers",
      async () => {
        const document = await open("headerless.poly");
        // The editor-title ▶ button and Ctrl+Alt+R both call this command.
        const before = api.runCount();
        await vscode.commands.executeCommand("omnic.run");
        const result = api.lastRun();
        assert.equal(api.runCount(), before + 1, "the Run command did not start a run");
        assert.ok(result);
        assert.equal(result.exitCode, 0, result.lines.join("\n"));
        assert.ok(result.lines.includes("[javascript] JavaScript made a label: AREA IS 28.27"), result.lines.join("\n"));
        assert.ok(!/^\s*\[(python|javascript)\]\s*$/m.test(document.getText()), "the file should have no headers");
      },
    ],
    [
      "a program with a C block runs from the Run button",
      async () => {
        const result = await api.runDocument(await open("c-stats.poly"));
        assert.equal(result?.exitCode, 0, result?.lines.join(" | "));
        assert.ok(result?.lines.includes("[javascript] mean 13.00, standard deviation 2.53"), result?.lines.join(" | "));
      },
    ],
    [
      "runs show in an Omnic terminal tab by default",
      async () => {
        await api.runDocument(await open("hello.poly"));
        assert.equal(api.runTerminalName(), "Omnic: hello.poly");
        assert.ok(vscode.window.terminals.some((terminal) => terminal.name === "Omnic: hello.poly"));
      },
    ],
    [
      "Ctrl+C in the Omnic terminal stops a running program",
      async () => {
        const running = api.runDocument(await open("loop.poly"));
        const started = Date.now();
        while (!api.isRunning() && Date.now() - started < 20000) {
          await new Promise((resolve) => setTimeout(resolve, 100));
        }
        await new Promise((resolve) => setTimeout(resolve, 1500)); // let the loop begin
        const terminal = vscode.window.terminals.find((item) => item.name === "Omnic: loop.poly");
        assert.ok(terminal, "no Omnic terminal for the run");
        terminal.sendText("\x03", false); // Ctrl+C
        const result = await running;
        assert.equal(result?.exitCode, 130, result?.lines.join("\n"));
        assert.ok(result?.lines.includes("[python] looping"), result?.lines.join("\n"));
        assert.equal(api.isRunning(), false);
      },
    ],
    [
      "commands are registered",
      async () => {
        const commands = await vscode.commands.getCommands(true);
        for (const name of ["omnic.run", "omnic.stop", "omnic.inspect", "omnic.doctor", "omnic.showOutput", "omnic.openSetupGuide"]) {
          assert.ok(commands.includes(name), `${name} is missing`);
        }
      },
    ],
    [
      "inspection shows explicit choices and reports no problems for a good file",
      async () => {
        const document = await open("hello.poly");
        const report = await api.inspectNow(document);
        assert.ok(report && report.runnable);
        assert.deepEqual(report.statements.map((s) => [s.language, s.method]), [
          ["python", "header"],
          ["javascript", "header"],
          ["python", "header"],
        ]);
        assert.equal(vscode.languages.getDiagnostics(document.uri).length, 0);
      },
    ],
    [
      "an undecided statement gets an inline problem, a hover, and quick fixes",
      async () => {
        const document = await open("needs-a-tag.poly");
        const report = await api.inspectNow(document);
        assert.ok(report && !report.runnable);
        const diagnostics = vscode.languages.getDiagnostics(document.uri);
        assert.equal(diagnostics.length, 1);
        assert.equal(diagnostics[0].source, "omnic");
        assert.equal(diagnostics[0].range.start.line, 1);
        assert.match(diagnostics[0].message, /could be Python or JavaScript/);

        const hovers = await vscode.commands.executeCommand<vscode.Hover[]>(
          "vscode.executeHoverProvider", document.uri, new vscode.Position(1, 3)
        );
        const hoverText = hovers.flatMap((hover) => hover.contents.map((part) => (typeof part === "string" ? part : part.value))).join("\n");
        assert.match(hoverText, /language not decided/);

        const actions = await vscode.commands.executeCommand<vscode.CodeAction[]>(
          "vscode.executeCodeActionProvider", document.uri, diagnostics[0].range
        );
        const titles = actions.map((action) => action.title);
        assert.ok(titles.some((title) => title.includes("Mark as Python")), titles.join(" | "));
        assert.ok(titles.some((title) => title.includes("Mark as JavaScript")), titles.join(" | "));
      },
    ],
    [
      "applying a quick fix resolves the statement",
      async () => {
        const document = await open("needs-a-tag.poly");
        await api.inspectNow(document);
        const diagnostics = vscode.languages.getDiagnostics(document.uri);
        const actions = await vscode.commands.executeCommand<vscode.CodeAction[]>(
          "vscode.executeCodeActionProvider", document.uri, diagnostics[0].range
        );
        const fix = actions.find((action) => action.title.includes("Mark as Python"));
        assert.ok(fix?.edit);
        assert.ok(await vscode.workspace.applyEdit(fix.edit));
        assert.match(document.lineAt(1).text, /# py$/);
        const report = await api.inspectNow(document);
        assert.ok(report && report.runnable);
        assert.equal(report.statements[1].method, "tag");
        assert.equal(vscode.languages.getDiagnostics(document.uri).length, 0);
      },
    ],
    [
      "opening and inspecting a file never runs its code",
      async () => {
        const document = await open("side-effect.poly");
        await api.inspectNow(document);
        await new Promise((resolve) => setTimeout(resolve, 1500)); // let automatic inspection finish too
        assert.equal(fs.existsSync(marker), false, "the program ran although it was only opened");
      },
    ],
    [
      "running shows language-labelled output",
      async () => {
        const result = await api.runDocument(await open("hello.poly"));
        assert.ok(result);
        assert.equal(result.exitCode, 0);
        assert.ok(result.lines.includes("[python] Python produced 10"), result.lines.join("\n"));
        assert.ok(result.lines.includes("[javascript] JavaScript changed it to 30"));
        assert.ok(result.lines.includes("Finished."));
        assert.equal(api.isRunning(), false);
      },
    ],
    [
      "running the fixed file works and a run does execute code",
      async () => {
        const result = await api.runDocument(await open("side-effect.poly"));
        assert.equal(result?.exitCode, 0);
        assert.equal(fs.existsSync(marker), true);
      },
    ],
    [
      "a runtime error is marked on its original line",
      async () => {
        const document = await open("error-line.poly");
        const result = await api.runDocument(document);
        assert.ok(result);
        assert.equal(result.exitCode, 1);
        assert.equal(result.errorLine, 5);
        const diagnostics = vscode.languages.getDiagnostics(document.uri).filter((item) => item.source === "omnic run");
        assert.equal(diagnostics.length, 1);
        assert.equal(diagnostics[0].range.start.line, 4);
        assert.match(diagnostics[0].message, /is not a price/);
      },
    ],
    [
      "the run and inspect commands work from the command palette path",
      async () => {
        await open("hello.poly");
        await vscode.commands.executeCommand("omnic.inspect");
        await vscode.commands.executeCommand("omnic.doctor");
      },
    ],
  ];

  const passed: string[] = [];
  const failed: { name: string; error: string }[] = [];
  for (const [name, body] of checks) {
    try {
      await body();
      passed.push(name);
    } catch (error) {
      failed.push({ name, error: error instanceof Error ? `${error.message}\n${error.stack ?? ""}` : String(error) });
    }
  }
  const resultFile = process.env.OMNIC_STUDIO_TEST_RESULT;
  if (resultFile) {
    fs.writeFileSync(resultFile, JSON.stringify({ passed, failed }, null, 2), "utf8");
  }
  if (failed.length > 0) {
    throw new Error(`${failed.length} check(s) failed: ${failed.map((item) => item.name).join("; ")}`);
  }
}
