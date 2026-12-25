/**
 * Finds and starts the `omnic` command.
 *
 * This file has no dependency on VS Code, so it can be tested with plain
 * Node.js against the real command.
 */
import { spawn } from "child_process";
import * as readline from "readline";
import {
  DoctorReport,
  InspectReport,
  RunEvent,
  parseDoctorReport,
  parseInspectReport,
  parseRunEvent,
} from "./model";

export interface CliCommand {
  program: string;
  args: string[];
}

export interface CliOptions {
  /** Value of the `omnic.command` setting. Empty means "look for it". */
  configured?: string;
  /** Value of the `omnic.python` setting: the Python that starts the bundled runner. */
  python?: string;
  /**
   * Path of the runner bundled inside the extension (runner/run_omnic.py).
   * It is the same Omnic version as the extension, so the two always agree.
   */
  bundledRunner?: string;
  env?: NodeJS.ProcessEnv;
}

/** The omnic command could not be started at all. */
export class CliNotFound extends Error {
  constructor(readonly tried: string[]) {
    super(
      "Omnic could not start. Tried: " +
        tried.join(", ") +
        ". Omnic needs Python 3.10 or newer: install it from https://www.python.org and restart VS Code, " +
        "or set the `omnic.python` setting to the full path of a python.exe."
    );
  }
}

/** The omnic command ran but did not produce a usable reply. */
export class CliFailed extends Error {
  constructor(message: string, readonly exitCode: number | null, readonly stderr: string) {
    super(message);
  }
}

/** Split a command line into words, honouring double and single quotes. */
export function splitCommandLine(text: string): string[] {
  const words: string[] = [];
  let current = "";
  let quote: string | null = null;
  let started = false;
  for (const char of text) {
    if (quote) {
      if (char === quote) {
        quote = null;
      } else {
        current += char;
      }
    } else if (char === '"' || char === "'") {
      quote = char;
      started = true;
    } else if (char === " " || char === "\t") {
      if (started || current) {
        words.push(current);
      }
      current = "";
      started = false;
    } else {
      current += char;
    }
  }
  if (started || current) {
    words.push(current);
  }
  return words;
}

/**
 * The commands to try, in order.
 *
 * 1. The `omnic.command` setting, if set: only that.
 * 2. The runner bundled in the extension, started by the `omnic.python`
 *    setting or by the Python found on this machine. This needs no
 *    installation beyond Python itself.
 * 3. An `omnic` installed with pip.
 */
export function candidateCommands(
  configured: string,
  platform: string = process.platform,
  bundledRunner?: string,
  python?: string
): CliCommand[] {
  const words = splitCommandLine(configured.trim());
  if (words.length > 0) {
    return [{ program: words[0], args: words.slice(1) }];
  }
  const candidates: CliCommand[] = [];
  const chosenPython = python?.trim();
  if (bundledRunner) {
    if (chosenPython) {
      candidates.push({ program: chosenPython, args: [bundledRunner] });
    } else if (platform === "win32") {
      candidates.push({ program: "py", args: ["-3", bundledRunner] });
      candidates.push({ program: "python", args: [bundledRunner] });
    } else {
      candidates.push({ program: "python3", args: [bundledRunner] });
      candidates.push({ program: "python", args: [bundledRunner] });
    }
  }
  candidates.push({ program: "omnic", args: [] });
  if (platform === "win32") {
    candidates.push({ program: "py", args: ["-m", "omnic"] });
  }
  candidates.push({ program: "python", args: ["-m", "omnic"] });
  if (platform !== "win32") {
    candidates.push({ program: "python3", args: ["-m", "omnic"] });
  }
  return candidates;
}

interface Collected {
  code: number | null;
  stdout: string;
  stderr: string;
}

function collect(
  command: CliCommand,
  args: string[],
  options: { stdin?: string; cwd?: string; env?: NodeJS.ProcessEnv; timeoutMs?: number }
): Promise<Collected> {
  return new Promise((resolve, reject) => {
    const child = spawn(command.program, [...command.args, ...args], {
      cwd: options.cwd,
      env: options.env,
      windowsHide: true,
      stdio: ["pipe", "pipe", "pipe"],
    });
    let stdout = "";
    let stderr = "";
    const timer = options.timeoutMs ? setTimeout(() => child.kill(), options.timeoutMs) : undefined;
    child.stdout.setEncoding("utf8").on("data", (chunk: string) => (stdout += chunk));
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => (stderr += chunk));
    child.on("error", (error) => {
      if (timer) {
        clearTimeout(timer);
      }
      reject(error);
    });
    child.on("close", (code) => {
      if (timer) {
        clearTimeout(timer);
      }
      resolve({ code, stdout, stderr });
    });
    child.stdin.on("error", () => undefined); // the child may exit before reading
    child.stdin.end(options.stdin ?? "");
  });
}

export interface RunOptions {
  permissive?: boolean;
  /** False passes --no-predict: ask instead of predicting from nearby code. */
  predict?: boolean;
  timeoutSeconds?: number;
  extraArguments?: string[];
  cwd?: string;
}

export interface RunResult {
  exitCode: number | null;
  stderr: string;
}

export interface RunHandle {
  /** Ask the runner to stop. It ends its workers and exits with code 130. */
  stop(): void;
  done: Promise<RunResult>;
}

export class OmnicCli {
  private resolved: { command: CliCommand; version: string } | undefined;

  constructor(private readonly options: () => CliOptions = () => ({})) {}

  /** Forget the located command, for example after a setting changed. */
  reset(): void {
    this.resolved = undefined;
  }

  /** Find a working omnic command and remember it. */
  async locate(): Promise<{ command: CliCommand; version: string }> {
    if (this.resolved) {
      return this.resolved;
    }
    const { configured = "", env, bundledRunner, python } = this.options();
    const tried: string[] = [];
    for (const command of candidateCommands(configured, process.platform, bundledRunner, python)) {
      const shown = [command.program, ...command.args].join(" ");
      tried.push(`\`${shown}\``);
      try {
        const reply = await collect(command, ["--version"], { env, timeoutMs: 20000 });
        const match = /^omnic (\d+\.\d+\.\d+\S*)/.exec(reply.stdout.trim());
        if (reply.code === 0 && match) {
          this.resolved = { command, version: match[1] };
          return this.resolved;
        }
      } catch {
        // Not installed under this name; try the next one.
      }
    }
    throw new CliNotFound(tried);
  }

  private async json(args: string[], options: { stdin?: string; cwd?: string }, okCodes: number[]): Promise<unknown> {
    const { command } = await this.locate();
    const reply = await collect(command, args, { ...options, env: this.options().env, timeoutMs: 60000 });
    if (reply.code === null || !okCodes.includes(reply.code)) {
      throw new CliFailed(
        reply.stderr.trim() || `omnic ${args[0]} ended with exit code ${reply.code}.`,
        reply.code,
        reply.stderr
      );
    }
    try {
      return JSON.parse(reply.stdout);
    } catch {
      throw new CliFailed(`omnic ${args[0]} did not print valid JSON.`, reply.code, reply.stderr);
    }
  }

  async doctor(): Promise<DoctorReport> {
    return parseDoctorReport(await this.json(["doctor", "--json"], {}, [0, 4]));
  }

  /**
   * Inspect program text without running it.
   *
   * Always passes --offline: an editor must never send text to a classifier
   * just because a file was opened or edited.
   */
  async inspect(
    text: string,
    fileName: string,
    options: { permissive?: boolean; predict?: boolean; cwd?: string } = {}
  ): Promise<InspectReport> {
    const args = ["inspect", fileName, "--json", "--stdin", "--offline"];
    if (options.permissive) {
      args.push("--permissive");
    }
    if (options.predict === false) {
      args.push("--no-predict");
    }
    return parseInspectReport(await this.json(args, { stdin: text, cwd: options.cwd }, [0, 3, 4]));
  }

  /** Arguments for `omnic run`, exposed for tests. */
  static runArguments(file: string, options: RunOptions): string[] {
    const args = ["run", file, "--events", "--control-stdin"];
    if (options.timeoutSeconds !== undefined && options.timeoutSeconds >= 0) {
      args.push("--timeout", String(options.timeoutSeconds)); // 0 means no limit
    }
    if (options.permissive) {
      args.push("--permissive");
    }
    if (options.predict === false) {
      args.push("--no-predict");
    }
    return [...args, ...(options.extraArguments ?? [])];
  }

  /** Run a saved file and report progress through `onEvent`. */
  async run(file: string, options: RunOptions, onEvent: (event: RunEvent) => void): Promise<RunHandle> {
    const { command } = await this.locate();
    const child = spawn(command.program, [...command.args, ...OmnicCli.runArguments(file, options)], {
      cwd: options.cwd,
      env: this.options().env,
      windowsHide: true,
      stdio: ["pipe", "pipe", "pipe"],
    });
    let stderr = "";
    child.stderr.setEncoding("utf8").on("data", (chunk: string) => (stderr += chunk));
    child.stdin.on("error", () => undefined);
    const lines = readline.createInterface({ input: child.stdout.setEncoding("utf8") });
    let eventError: Error | undefined;
    lines.on("line", (line) => {
      try {
        const event = parseRunEvent(line);
        if (event) {
          onEvent(event);
        }
      } catch (error) {
        eventError = error as Error;
        child.kill();
      }
    });
    const done = new Promise<RunResult>((resolve, reject) => {
      child.on("error", reject);
      child.on("close", (exitCode) => {
        lines.close();
        if (eventError) {
          reject(eventError);
        } else {
          resolve({ exitCode, stderr });
        }
      });
    });
    let stopTimer: NodeJS.Timeout | undefined;
    done.finally(() => stopTimer && clearTimeout(stopTimer)).catch(() => undefined);
    return {
      stop: () => {
        if (child.exitCode !== null) {
          return;
        }
        child.stdin.end("stop\n");
        // The runner normally exits within a moment. If it does not, end it.
        stopTimer = setTimeout(() => child.kill(), 8000);
      },
      done,
    };
  }
}
