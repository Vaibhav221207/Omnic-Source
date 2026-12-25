/**
 * Omnic Studio: the VS Code side.
 *
 * This file only connects VS Code to the `omnic` command. It contains no
 * language detection and never executes program code itself:
 *
 * - Opening or editing a .poly file calls `omnic inspect`, which parses the
 *   text and runs nothing.
 * - Code runs only when the user chooses "Omnic: Run Program".
 */
import * as fs from "fs";
import * as path from "path";
import * as vscode from "vscode";
import { CliNotFound, OmnicCli, RunHandle } from "./cli";
import { InspectReport, InterfaceError } from "./model";
import * as present from "./present";

const LANGUAGE_ID = "poly";
const INSPECT_DELAY_MS = 450;

/** What a finished run looked like. Returned to callers and used by tests. */
export interface RunSummary {
  exitCode: number | null;
  lines: string[];
  errorLine: number | null;
}

/** Returned by activate() so tests can observe the extension. */
export interface StudioApi {
  inspectNow(document: vscode.TextDocument): Promise<InspectReport | undefined>;
  lastReport(uri: vscode.Uri): InspectReport | undefined;
  runDocument(document: vscode.TextDocument): Promise<RunSummary | undefined>;
  isRunning(): boolean;
  /** The command line used to start the runner, once found. */
  runnerCommand(): Promise<string[]>;
  /** How many runs have finished, and the last one, for tests of the Run command. */
  runCount(): number;
  lastRun(): RunSummary | undefined;
  /** The terminal tab that shows runs, when output goes to the terminal. */
  runTerminalName(): string | undefined;
}

function colorFor(language: string): string {
  if (language === "python") {
    return "omnic.pythonBlock";
  }
  if (language === "javascript") {
    return "omnic.javascriptBlock";
  }
  return "omnic.otherBlock";
}

function barDecoration(colorId: string): vscode.TextEditorDecorationType {
  const color = new vscode.ThemeColor(colorId);
  return vscode.window.createTextEditorDecorationType({
    isWholeLine: true,
    borderStyle: "solid",
    borderWidth: "0 0 0 3px",
    borderColor: color,
    overviewRulerColor: color,
    overviewRulerLane: vscode.OverviewRulerLane.Left,
  });
}

/**
 * The "Omnic" terminal tab that shows a run.
 *
 * It is a pseudo-terminal: VS Code draws it like any terminal, but the text
 * comes from Omnic's run events, so no shell is involved and nothing depends
 * on how the user's shell quotes paths. Ctrl+C stops the run.
 */
class RunTerminal implements vscode.Pseudoterminal {
  private readonly writer = new vscode.EventEmitter<string>();
  private readonly closer = new vscode.EventEmitter<void>();
  readonly onDidWrite = this.writer.event;
  readonly onDidClose = this.closer.event;
  private opened = false;
  private pending: string[] = [];
  private finished = false;

  constructor(private readonly onStop: () => void) {}

  open(): void {
    this.opened = true;
    for (const text of this.pending) {
      this.writer.fire(text);
    }
    this.pending = [];
  }

  close(): void {
    // Closing the tab while a program runs stops it.
    if (!this.finished) {
      this.onStop();
    }
  }

  handleInput(data: string): void {
    if (data === "\x03" && !this.finished) {
      this.writeLine("^C Stopping…");
      this.onStop();
    }
  }

  writeLine(line: string): void {
    const text = present.colorize(line).replace(/\r?\n/g, "\r\n") + "\r\n";
    if (this.opened) {
      this.writer.fire(text);
    } else {
      this.pending.push(text); // VS Code drops text written before open()
    }
  }

  finish(): void {
    this.finished = true;
  }
}

class Studio implements StudioApi {
  private readonly cli: OmnicCli;
  private readonly output = vscode.window.createOutputChannel("Omnic");
  private readonly problems = vscode.languages.createDiagnosticCollection("omnic");
  private readonly runProblems = vscode.languages.createDiagnosticCollection("omnic-run");
  private readonly status = vscode.window.createStatusBarItem(vscode.StatusBarAlignment.Left, 10);
  private readonly reports = new Map<string, InspectReport>();
  private readonly timers = new Map<string, NodeJS.Timeout>();
  private readonly bars = new Map<string, vscode.TextEditorDecorationType>();
  private readonly labelType = vscode.window.createTextEditorDecorationType({
    after: {
      color: new vscode.ThemeColor("editorCodeLens.foreground"),
      fontStyle: "italic",
      margin: "0 0 0 2.5em",
    },
  });
  private activeRun: RunHandle | undefined;
  private runTerminal: vscode.Terminal | undefined;
  private setupMessageShown = false;

  constructor(private readonly context: vscode.ExtensionContext) {
    const bundled = context.asAbsolutePath(path.join("runner", "run_omnic.py"));
    const bundledRunner = fs.existsSync(bundled) ? bundled : undefined;
    this.cli = new OmnicCli(() => ({
      configured: vscode.workspace.getConfiguration("omnic").get<string>("command", ""),
      python: vscode.workspace.getConfiguration("omnic").get<string>("python", ""),
      bundledRunner,
      env: process.env,
    }));
    this.status.name = "Omnic";
    context.subscriptions.push(this.output, this.problems, this.runProblems, this.status, this.labelType);
    this.register();
    for (const editor of vscode.window.visibleTextEditors) {
      this.onOpened(editor.document);
    }
    this.updateStatus();
  }

  // ----- wiring ----------------------------------------------------------------

  private register(): void {
    const subscriptions = this.context.subscriptions;
    const command = (name: string, handler: () => unknown) =>
      subscriptions.push(vscode.commands.registerCommand(name, handler));
    command("omnic.run", () => this.runActiveEditor());
    command("omnic.stop", () => this.stop());
    command("omnic.inspect", () => this.inspectActiveEditor());
    command("omnic.doctor", () => this.doctor());
    command("omnic.showOutput", () => this.output.show(true));
    command("omnic.openSetupGuide", () => this.openSetupGuide());

    subscriptions.push(
      vscode.workspace.onDidOpenTextDocument((document) => this.onOpened(document)),
      vscode.workspace.onDidSaveTextDocument((document) => {
        if (this.isPoly(document) && this.trigger() !== "manual") {
          this.schedule(document, 0);
        }
      }),
      vscode.workspace.onDidChangeTextDocument((event) => {
        if (!this.isPoly(event.document) || event.contentChanges.length === 0) {
          return;
        }
        this.runProblems.delete(event.document.uri);
        if (this.trigger() === "onType") {
          this.schedule(event.document, INSPECT_DELAY_MS);
        }
      }),
      vscode.workspace.onDidCloseTextDocument((document) => {
        const key = document.uri.toString();
        this.reports.delete(key);
        this.problems.delete(document.uri);
        this.runProblems.delete(document.uri);
        const timer = this.timers.get(key);
        if (timer) {
          clearTimeout(timer);
          this.timers.delete(key);
        }
      }),
      vscode.window.onDidChangeActiveTextEditor(() => this.updateStatus()),
      vscode.window.onDidChangeVisibleTextEditors((editors) => editors.forEach((editor) => this.decorate(editor))),
      vscode.workspace.onDidChangeConfiguration((event) => {
        if (event.affectsConfiguration("omnic")) {
          this.cli.reset();
          this.setupMessageShown = false;
          vscode.window.visibleTextEditors.forEach((editor) => this.onOpened(editor.document));
        }
      }),
      vscode.languages.registerHoverProvider(LANGUAGE_ID, {
        provideHover: (document, position) => {
          const report = this.reports.get(document.uri.toString());
          const statement = report && present.statementAtLine(report, position.line + 1);
          if (!report || !statement) {
            return undefined;
          }
          return new vscode.Hover(new vscode.MarkdownString(present.hoverMarkdown(statement, report.languages)));
        },
      }),
      vscode.languages.registerCodeActionsProvider(
        LANGUAGE_ID,
        { provideCodeActions: (document, _range, context) => this.codeActions(document, context) },
        { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] }
      )
    );
  }

  private isPoly(document: vscode.TextDocument): boolean {
    return document.languageId === LANGUAGE_ID;
  }

  private trigger(): string {
    return vscode.workspace.getConfiguration("omnic").get<string>("inspect.trigger", "onType");
  }

  private onOpened(document: vscode.TextDocument): void {
    // Opening a file only inspects it. Nothing is executed.
    if (this.isPoly(document) && this.trigger() !== "manual") {
      this.schedule(document, 0);
    }
  }

  private schedule(document: vscode.TextDocument, delay: number): void {
    const key = document.uri.toString();
    const existing = this.timers.get(key);
    if (existing) {
      clearTimeout(existing);
    }
    this.timers.set(
      key,
      setTimeout(() => {
        this.timers.delete(key);
        void this.inspectNow(document);
      }, delay)
    );
  }

  // ----- inspection ------------------------------------------------------------

  async inspectNow(document: vscode.TextDocument): Promise<InspectReport | undefined> {
    const version = document.version;
    const permissive = vscode.workspace.getConfiguration("omnic").get<boolean>("run.permissive", false);
    let report: InspectReport;
    try {
      report = await this.cli.inspect(document.getText(), document.fileName, {
        permissive,
        predict: vscode.workspace.getConfiguration("omnic").get<boolean>("predict", true),
        cwd: document.isUntitled ? undefined : path.dirname(document.fileName),
      });
    } catch (error) {
      this.inspectionFailed(document, error);
      return undefined;
    }
    if (document.isClosed || document.version !== version) {
      return undefined; // the text changed while we were waiting; a newer inspection is on its way
    }
    this.reports.set(document.uri.toString(), report);
    this.problems.set(
      document.uri,
      present.diagnostics(report).map((info) => {
        const start = new vscode.Position(info.startLine - 1, info.column ? info.column - 1 : 0);
        const endLine = Math.min(info.endLine, document.lineCount) - 1;
        const range = new vscode.Range(start, document.lineAt(Math.max(endLine, start.line)).range.end);
        const diagnostic = new vscode.Diagnostic(
          range,
          info.message,
          info.severity === "warning"
            ? vscode.DiagnosticSeverity.Warning
            : info.severity === "info"
              ? vscode.DiagnosticSeverity.Information
              : vscode.DiagnosticSeverity.Error
        );
        diagnostic.source = "omnic";
        diagnostic.code = info.code;
        return diagnostic;
      })
    );
    vscode.window.visibleTextEditors
      .filter((editor) => editor.document === document)
      .forEach((editor) => this.decorate(editor));
    this.updateStatus();
    return report;
  }

  lastReport(uri: vscode.Uri): InspectReport | undefined {
    return this.reports.get(uri.toString());
  }

  private inspectionFailed(document: vscode.TextDocument, error: unknown): void {
    this.reports.delete(document.uri.toString());
    this.problems.delete(document.uri);
    vscode.window.visibleTextEditors
      .filter((editor) => editor.document === document)
      .forEach((editor) => this.decorate(editor));
    const message = error instanceof Error ? error.message : String(error);
    this.output.appendLine(`Inspection failed: ${message}`);
    if (error instanceof CliNotFound || error instanceof InterfaceError) {
      this.status.text = "$(warning) Omnic: setup needed";
      this.status.tooltip = message;
      this.status.command = "omnic.openSetupGuide";
      this.status.show();
      if (!this.setupMessageShown) {
        this.setupMessageShown = true;
        void vscode.window.showErrorMessage(`Omnic Studio: ${message}`, "Open Setup Guide", "Open Settings").then((choice) => {
          if (choice === "Open Setup Guide") {
            void this.openSetupGuide();
          } else if (choice === "Open Settings") {
            void vscode.commands.executeCommand("workbench.action.openSettings", "omnic.command");
          }
        });
      }
    } else {
      this.status.text = "$(warning) Omnic: inspection failed";
      this.status.tooltip = message;
      this.status.command = "omnic.showOutput";
      this.status.show();
    }
  }

  private bar(key: string, colorId: string): vscode.TextEditorDecorationType {
    let type = this.bars.get(key);
    if (!type) {
      type = barDecoration(colorId);
      this.bars.set(key, type);
      this.context.subscriptions.push(type);
    }
    return type;
  }

  private decorate(editor: vscode.TextEditor): void {
    if (!this.isPoly(editor.document)) {
      return;
    }
    const report = this.reports.get(editor.document.uri.toString());
    const ranges = new Map<vscode.TextEditorDecorationType, vscode.Range[]>();
    for (const type of this.bars.values()) {
      ranges.set(type, []);
    }
    const labels: vscode.DecorationOptions[] = [];
    const showLabels = vscode.workspace.getConfiguration("omnic").get<boolean>("showInlineLabels", true);
    const lastLine = editor.document.lineCount;
    for (const marker of report ? present.markers(report) : []) {
      if (marker.startLine > lastLine) {
        continue;
      }
      let type: vscode.TextEditorDecorationType;
      if (marker.kind === "language" && marker.language) {
        type = this.bar(`language:${marker.language}`, colorFor(marker.language));
      } else if (marker.kind === "guessed") {
        type = this.bar("guessed", "omnic.guessedBlock");
      } else {
        type = this.bar("unresolved", "omnic.unresolvedBlock");
      }
      const end = Math.min(marker.endLine, lastLine);
      const list = ranges.get(type) ?? [];
      list.push(new vscode.Range(marker.startLine - 1, 0, end - 1, 0));
      ranges.set(type, list);
      if (showLabels) {
        const lineEnd = editor.document.lineAt(marker.startLine - 1).range.end;
        labels.push({
          range: new vscode.Range(lineEnd, lineEnd),
          renderOptions: { after: { contentText: marker.label } },
        });
      }
    }
    for (const [type, list] of ranges) {
      editor.setDecorations(type, list);
    }
    editor.setDecorations(this.labelType, labels);
  }

  private updateStatus(): void {
    const editor = vscode.window.activeTextEditor;
    if (!editor || !this.isPoly(editor.document)) {
      this.status.hide();
      return;
    }
    if (this.activeRun) {
      this.status.text = "$(sync~spin) Omnic: running";
      this.status.tooltip = "Click to stop the running program (Ctrl+Alt+K)";
      this.status.command = "omnic.stop";
      this.status.show();
      return;
    }
    const report = this.reports.get(editor.document.uri.toString());
    if (!report) {
      this.status.text = "Omnic";
      this.status.tooltip = "Click to inspect this file (Ctrl+Alt+I)";
      this.status.command = "omnic.inspect";
      this.status.show();
      return;
    }
    const missing = present.runtimeProblemText(report);
    const text = present.summary(report);
    this.status.text = report.runnable && !missing ? `$(check) Omnic: ${text}` : `$(warning) Omnic: ${missing && report.runnable ? "runtime missing" : text}`;
    this.status.tooltip = missing ?? (report.runnable ? "Ready to run (Ctrl+Alt+R). Click to inspect." : "Click to see the inspection report.");
    this.status.command = missing ? "omnic.doctor" : "omnic.inspect";
    this.status.accessibilityInformation = { label: `Omnic: ${text}` };
    this.status.show();
  }

  private codeActions(document: vscode.TextDocument, context: vscode.CodeActionContext): vscode.CodeAction[] {
    const report = this.reports.get(document.uri.toString());
    if (!report) {
      return [];
    }
    const actions: vscode.CodeAction[] = [];
    for (const diagnostic of context.diagnostics) {
      if (diagnostic.source !== "omnic") {
        continue;
      }
      const problem = report.problems.find(
        (item) => item.kind === diagnostic.code && item.line === diagnostic.range.start.line + 1
      );
      if (!problem) {
        continue;
      }
      for (const fix of present.quickFixes(report, problem)) {
        const action = new vscode.CodeAction(fix.title, vscode.CodeActionKind.QuickFix);
        action.diagnostics = [diagnostic];
        action.edit = new vscode.WorkspaceEdit();
        const line = Math.min(fix.edit.line, document.lineCount) - 1;
        if (fix.edit.kind === "append") {
          action.edit.insert(document.uri, document.lineAt(line).range.end, fix.edit.text);
        } else {
          action.edit.insert(document.uri, new vscode.Position(line, 0), fix.edit.text + "\n");
        }
        actions.push(action);
      }
    }
    return actions;
  }

  private async inspectActiveEditor(): Promise<void> {
    const editor = vscode.window.activeTextEditor;
    if (!editor || !this.isPoly(editor.document)) {
      void vscode.window.showInformationMessage("Open a .poly file to inspect it.");
      return;
    }
    const report = await this.inspectNow(editor.document);
    if (!report) {
      return;
    }
    this.output.appendLine("");
    this.output.appendLine(`Inspection of ${report.file} (${report.mode} mode). Nothing was executed.`);
    for (const marker of present.markers(report)) {
      const where = marker.startLine === marker.endLine ? `line ${marker.startLine}` : `lines ${marker.startLine}-${marker.endLine}`;
      this.output.appendLine(`  ${where.padEnd(14)} ${marker.label.padEnd(36)} ${marker.statement.excerpt}`);
      for (const reason of [...marker.statement.reasons, ...marker.statement.hints, ...marker.statement.notes]) {
        this.output.appendLine(`      - ${reason}`);
      }
    }
    for (const info of present.diagnostics(report)) {
      this.output.appendLine(`  ${info.severity}: line ${info.startLine}: ${info.message}`);
    }
    const missing = present.runtimeProblemText(report);
    if (missing) {
      this.output.appendLine(missing);
    }
    this.output.appendLine(report.runnable ? "Ready to run." : "Not runnable yet.");
    this.output.show(true);
  }

  // ----- running ---------------------------------------------------------------

  private finishedRuns = 0;
  private latestRun: RunSummary | undefined;

  runCount(): number {
    return this.finishedRuns;
  }

  runTerminalName(): string | undefined {
    return this.runTerminal && vscode.window.terminals.includes(this.runTerminal) ? this.runTerminal.name : undefined;
  }

  lastRun(): RunSummary | undefined {
    return this.latestRun;
  }

  async runnerCommand(): Promise<string[]> {
    const { command } = await this.cli.locate();
    return [command.program, ...command.args];
  }

  isRunning(): boolean {
    return this.activeRun !== undefined;
  }

  private async setRunning(handle: RunHandle | undefined): Promise<void> {
    this.activeRun = handle;
    await vscode.commands.executeCommand("setContext", "omnic.running", handle !== undefined);
    this.updateStatus();
  }

  private async runActiveEditor(): Promise<void> {
    const editor = vscode.window.activeTextEditor;
    if (!editor || !this.isPoly(editor.document)) {
      void vscode.window.showInformationMessage("Open a .poly file to run it.");
      return;
    }
    const result = await this.runDocument(editor.document);
    if (result && result.exitCode !== 0 && result.exitCode !== 130) {
      const where = result.errorLine ? ` (line ${result.errorLine})` : "";
      const choice = await vscode.window.showErrorMessage(
        `Omnic: the program did not finish${where}. The Omnic ${this.showsInTerminal() ? "terminal" : "output"} has the details.`,
        ...(result.errorLine ? ["Go to Line"] : []),
        "Show Output"
      );
      if (choice === "Go to Line" && result.errorLine) {
        const position = new vscode.Position(result.errorLine - 1, 0);
        const shown = await vscode.window.showTextDocument(editor.document);
        shown.selection = new vscode.Selection(position, position);
        shown.revealRange(new vscode.Range(position, position), vscode.TextEditorRevealType.InCenter);
      } else if (choice === "Show Output") {
        this.showRunOutput();
      }
    }
  }

  private showsInTerminal(): boolean {
    return vscode.workspace.getConfiguration("omnic").get<string>("run.showIn", "terminal") === "terminal";
  }

  private showRunOutput(): void {
    if (this.showsInTerminal() && this.runTerminal && vscode.window.terminals.includes(this.runTerminal)) {
      this.runTerminal.show(true);
    } else {
      this.output.show(true);
    }
  }

  /** A fresh "Omnic" terminal tab for one run; the previous one is closed. */
  private openRunTerminal(document: vscode.TextDocument): RunTerminal {
    this.runTerminal?.dispose();
    const pty = new RunTerminal(() => this.stop());
    this.runTerminal = vscode.window.createTerminal({
      name: `Omnic: ${path.basename(document.fileName)}`,
      pty,
      iconPath: new vscode.ThemeIcon("play"),
      isTransient: true,
    });
    this.runTerminal.show(true);
    return pty;
  }

  async runDocument(document: vscode.TextDocument): Promise<RunSummary | undefined> {
    if (!vscode.workspace.isTrusted) {
      const choice = await vscode.window.showWarningMessage(
        "Omnic runs programs with your own permissions and is not a sandbox, so it does not run them in an untrusted workspace.",
        "Manage Workspace Trust"
      );
      if (choice) {
        void vscode.commands.executeCommand("workbench.trust.manage");
      }
      return undefined;
    }
    if (this.activeRun) {
      void vscode.window.showInformationMessage("An Omnic program is already running. Stop it first (Ctrl+Alt+K).");
      return undefined;
    }
    if (document.isUntitled || document.isDirty) {
      // The runner reads the file from disk, so what runs is what is saved.
      if (!(await document.save())) {
        void vscode.window.showInformationMessage("Save the file to run it.");
        return undefined;
      }
    }
    const config = vscode.workspace.getConfiguration("omnic");
    const formatter = new present.OutputFormatter();
    const summary: RunSummary = { exitCode: null, lines: [], errorLine: null };
    const terminal = this.showsInTerminal() ? this.openRunTerminal(document) : undefined;
    const write = (line: string) => {
      summary.lines.push(line);
      if (terminal) {
        terminal.writeLine(line);
      } else {
        this.output.appendLine(line);
      }
    };
    this.runProblems.delete(document.uri);
    if (!terminal) {
      this.output.appendLine("");
      this.output.show(true);
    }
    try {
      const handle = await this.cli.run(
        document.fileName,
        {
          permissive: config.get<boolean>("run.permissive", false),
          predict: config.get<boolean>("predict", true),
          timeoutSeconds: config.get<number>("run.timeoutSeconds", 30),
          extraArguments: config.get<string[]>("run.extraArguments", []),
          cwd: path.dirname(document.fileName),
        },
        (event) => {
          formatter.format(event).forEach(write);
          if (event.event === "error" && event.line) {
            summary.errorLine = event.line;
            const line = Math.min(event.line, document.lineCount) - 1;
            const diagnostic = new vscode.Diagnostic(
              document.lineAt(line).range,
              event.message,
              vscode.DiagnosticSeverity.Error
            );
            diagnostic.source = "omnic run";
            diagnostic.code = event.kind;
            this.runProblems.set(document.uri, [diagnostic]);
          }
        }
      );
      await this.setRunning(handle);
      const result = await handle.done;
      summary.exitCode = result.exitCode;
      if (result.stderr.trim()) {
        result.stderr.trim().split(/\r?\n/).forEach(write);
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      write(`Could not run: ${message}`);
      if (error instanceof CliNotFound) {
        void vscode.window.showErrorMessage(`Omnic Studio: ${message}`, "Open Setup Guide").then((choice) => {
          if (choice) {
            void this.openSetupGuide();
          }
        });
      }
    } finally {
      terminal?.finish();
      await this.setRunning(undefined);
    }
    this.finishedRuns += 1;
    this.latestRun = summary;
    if (summary.exitCode === 0) {
      vscode.window.setStatusBarMessage("Omnic: finished", 4000);
    }
    return summary;
  }

  private stop(): void {
    if (this.activeRun) {
      if (!this.showsInTerminal()) {
        this.output.appendLine("Stopping…");
      }
      this.activeRun.stop();
    }
  }

  // ----- setup help ------------------------------------------------------------

  private async doctor(): Promise<void> {
    try {
      const report = await this.cli.doctor();
      const located = await this.cli.locate();
      this.output.appendLine("");
      this.output.appendLine(`Using: ${[located.command.program, ...located.command.args].join(" ")}`);
      present.doctorText(report).split("\n").forEach((line) => this.output.appendLine(line));
      this.output.show(true);
      if (report.ok && report.all_available !== false) {
        void vscode.window.showInformationMessage(`Omnic ${report.omnic_version}: all supported runtimes are available.`);
      } else if (report.ok) {
        const missing = present.missingRuntimeText(report.languages) ?? "";
        void vscode.window.showInformationMessage(
          `Omnic ${report.omnic_version}: Python and JavaScript are ready. ${missing}`
        );
      } else {
        const missing = present.missingRuntimeText(report.languages) ?? "A runtime is missing.";
        void vscode.window.showWarningMessage(`Omnic: ${missing}`, "Open Setup Guide").then((choice) => {
          if (choice) {
            void this.openSetupGuide();
          }
        });
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      this.output.appendLine(`Runtime check failed: ${message}`);
      void vscode.window.showErrorMessage(`Omnic Studio: ${message}`, "Open Setup Guide").then((choice) => {
        if (choice) {
          void this.openSetupGuide();
        }
      });
    }
  }

  private async openSetupGuide(): Promise<void> {
    const guide = vscode.Uri.joinPath(this.context.extensionUri, "media", "setup.md");
    await vscode.commands.executeCommand("markdown.showPreview", guide);
  }

  dispose(): void {
    this.activeRun?.stop();
    this.runTerminal?.dispose();
    for (const timer of this.timers.values()) {
      clearTimeout(timer);
    }
  }
}

let studio: Studio | undefined;

export function activate(context: vscode.ExtensionContext): StudioApi {
  studio = new Studio(context);
  return studio;
}

export function deactivate(): void {
  studio?.dispose();
  studio = undefined;
}
