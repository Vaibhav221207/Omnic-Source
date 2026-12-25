/**
 * Turns Omnic reports into things an editor can show: labels, hover text,
 * diagnostics, quick fixes, and output lines.
 *
 * Everything here is a plain function of the report, with no dependency on
 * VS Code, so it can be unit tested. Lines are 1-based, as in the reports.
 */
import { DoctorReport, InspectReport, Language, Problem, RunEvent, Statement } from "./model";

export function displayName(languages: Language[], name: string | null): string {
  if (!name) {
    return "undecided";
  }
  return languages.find((language) => language.name === name)?.display_name ?? name;
}

const METHOD_WORDS: Record<string, string> = {
  header: "header",
  tag: "inline tag",
  syntax: "inferred from syntax",
  names: "inferred from names",
  pattern: "inferred from a pattern",
  equivalent: "same in every language",
  classifier: "chosen by classifier",
  guess: "guessed (permissive)",
  predicted: "predicted from nearby code",
  failure: "the other language would fail",
};

/** Short text shown at the end of a statement's first line. */
export function statementLabel(statement: Statement, languages: Language[]): string {
  if (statement.status === "unresolved") {
    return "needs a language";
  }
  if (statement.status === "error") {
    return "not valid code";
  }
  const how = METHOD_WORDS[statement.method ?? ""] ?? statement.method ?? "";
  return `${displayName(languages, statement.language)} · ${how}`;
}

export type MarkerKind = "language" | "unresolved" | "guessed" | "error";

export interface Marker {
  kind: MarkerKind;
  language: string | null;
  startLine: number;
  endLine: number;
  label: string;
  statement: Statement;
}

/** One marker per statement, describing how its lines should be decorated. */
export function markers(report: InspectReport): Marker[] {
  return report.statements.map((statement) => {
    let kind: MarkerKind = "language";
    if (statement.status === "unresolved") {
      kind = "unresolved";
    } else if (statement.status === "guessed") {
      kind = "guessed";
    } else if (statement.status === "error") {
      kind = "error";
    }
    return {
      kind,
      language: statement.language,
      startLine: statement.start_line,
      endLine: statement.end_line,
      label: statementLabel(statement, report.languages),
      statement,
    };
  });
}

export function statementAtLine(report: InspectReport, line: number): Statement | undefined {
  return report.statements.find((statement) => statement.start_line <= line && line <= statement.end_line);
}

/** Markdown shown when hovering over a statement. */
export function hoverMarkdown(statement: Statement, languages: Language[]): string {
  const lines: string[] = [];
  const where =
    statement.start_line === statement.end_line
      ? `line ${statement.start_line}`
      : `lines ${statement.start_line}–${statement.end_line}`;
  if (statement.status === "unresolved") {
    lines.push(`**Omnic: language not decided** (${where})`);
  } else if (statement.status === "error") {
    lines.push(`**Omnic: not valid code** (${where})`);
  } else {
    lines.push(`**Omnic: ${statementLabel(statement, languages)}** (${where})`);
  }
  if (statement.reasons.length > 0) {
    lines.push("", "Why:");
    for (const reason of statement.reasons) {
      lines.push(`- ${reason}`);
    }
  }
  const checked = statement.candidates.filter((candidate) => candidate.syntax !== "unchecked");
  if (checked.length > 0) {
    lines.push("", "Candidates:");
    for (const candidate of checked) {
      const name = displayName(languages, candidate.language);
      if (candidate.syntax === "error") {
        lines.push(`- ${name}: not valid syntax (${candidate.message ?? "no detail"})`);
      } else if (candidate.possible) {
        lines.push(`- ${name}: valid syntax`);
      } else {
        lines.push(`- ${name}: valid syntax, ruled out by local evidence`);
      }
    }
  }
  for (const note of [...statement.hints, ...statement.notes]) {
    lines.push("", `_${note}_`);
  }
  if (statement.method === "predicted") {
    lines.push("", "_A prediction from nearby code and clues, not a certainty. Add a tag (Ctrl+.) if it is wrong._");
  } else if (statement.method === "classifier" && statement.classifier_confidence !== null) {
    lines.push("", "_The classifier's confidence is its own figure, not a measured accuracy._");
  } else if (!statement.explicit && statement.status === "resolved") {
    lines.push("", "_Local evidence is a set of rules, not a probability. Add a header or tag to make the choice explicit._");
  }
  return lines.join("\n");
}

export interface DiagnosticInfo {
  startLine: number;
  endLine: number;
  column: number | null;
  severity: "error" | "warning" | "info";
  message: string;
  code: string;
  problem: Problem;
}

export function diagnostics(report: InspectReport): DiagnosticInfo[] {
  return report.problems.map((problem) => ({
    startLine: problem.line,
    endLine: Math.max(problem.end_line ?? problem.line, problem.line),
    column: problem.column,
    severity: problem.severity === "warning" || problem.severity === "info" ? problem.severity : "error",
    message: [problem.message, ...problem.details.map((detail) => `  • ${detail}`)].join("\n"),
    code: problem.kind,
    problem,
  }));
}

export interface QuickFix {
  title: string;
  /** "append": add text at the end of a line. "insertAbove": add a new line above a line. */
  edit: { kind: "append" | "insertAbove"; line: number; text: string };
}

/** Ways to make an undecided or guessed statement explicit. */
export function quickFixes(report: InspectReport, problem: Problem): QuickFix[] {
  if (!["unresolved", "guess", "predicted"].includes(problem.kind) || problem.statement === null) {
    return [];
  }
  const statement = report.statements[problem.statement];
  if (!statement) {
    return [];
  }
  const fixes: QuickFix[] = [];
  const possible = statement.candidates.filter((candidate) => candidate.syntax === "ok");
  for (const candidate of possible) {
    const language = report.languages.find((item) => item.name === candidate.language);
    if (!language) {
      continue;
    }
    if (!language.tag) {
      continue;
    }
    fixes.push({
      title: `Mark as ${language.display_name} with the tag \`${language.tag}\``,
      edit: { kind: "append", line: statement.end_line, text: `  ${language.tag}` },
    });
  }
  for (const candidate of possible) {
    const language = report.languages.find((item) => item.name === candidate.language);
    if (!language) {
      continue;
    }
    fixes.push({
      title: `Insert a ${language.header} header above line ${statement.start_line}`,
      edit: { kind: "insertAbove", line: statement.start_line, text: language.header },
    });
  }
  return fixes;
}

/** Plain-text explanation of missing runtimes, or undefined when all are present. */
export function missingRuntimeText(languages: Language[]): string | undefined {
  const missing = languages.filter((language) => !language.available);
  if (missing.length === 0) {
    return undefined;
  }
  return missing
    .map((language) =>
      [`${language.display_name} is not available.`, language.problem, language.hint, `Needs: ${language.requirements}`]
        .filter(Boolean)
        .join(" ")
    )
    .join("\n");
}

export function doctorText(report: DoctorReport): string {
  const lines = [`Omnic ${report.omnic_version} on ${report.platform}`];
  for (const language of report.languages) {
    if (language.available) {
      lines.push(`  [ok]      ${language.display_name} ${language.version ?? ""} (${language.executable ?? ""})`);
    } else {
      lines.push(`  [missing] ${language.display_name}: ${language.problem ?? "not available"}`);
      if (language.hint) {
        lines.push(`            ${language.hint}`);
      }
    }
    lines.push(`            Needs: ${language.requirements}`);
  }
  lines.push(report.ok ? "All supported runtimes are available." : "Some runtimes are missing.");
  return lines.join("\n");
}

export function summary(report: InspectReport): string {
  const unresolved = report.statements.filter((statement) => statement.status === "unresolved").length;
  const errors = report.problems.filter((problem) => problem.severity === "error").length;
  if (report.runnable) {
    const guessed = report.statements.filter((statement) => statement.status === "guessed").length;
    const predicted = report.statements.filter((statement) => statement.method === "predicted").length;
    if (guessed > 0) {
      return `${guessed} guessed`;
    }
    return predicted > 0 ? `ready · ${predicted} predicted` : "ready";
  }
  if (unresolved > 0 && unresolved === errors) {
    return unresolved === 1 ? "1 statement needs a language" : `${unresolved} statements need a language`;
  }
  return errors === 1 ? "1 problem" : `${errors} problems`;
}

/**
 * Formats run events as lines for an output panel.
 *
 * Program output is labelled per line with its language, so a line is held
 * back until it is complete.
 */
export class OutputFormatter {
  /** Unfinished lines, keyed by language and stream, waiting for their newline. */
  private partial = new Map<string, { language: string; stream: string; text: string }>();
  private stopped = false;

  /** Returns complete lines (without trailing newline) to append to the panel. */
  format(event: RunEvent): string[] {
    switch (event.event) {
      case "start":
        return [
          `Running ${event.file} (${event.mode} mode, ${event.blocks} block${event.blocks === 1 ? "" : "s"})`,
          ...event.warnings.map((warning) => `warning: line ${warning.line}: ${warning.message}`),
          ...(event.notices ?? []).map((notice) => `note: line ${notice.line}: ${notice.message}`),
        ];
      case "not_runnable":
        return [
          `Not run: ${event.file}`,
          ...event.problems.flatMap((problem) => [
            `${problem.severity}: line ${problem.line}: ${problem.message}`,
            ...problem.details.map((detail) => `    - ${detail}`),
          ]),
          "Nothing was run.",
        ];
      case "block_start":
        return [];
      case "output": {
        // Output may come from a block or from background work (index null),
        // such as a server answering a request; either way it has a language.
        const language = event.language ?? "omnic";
        const key = `${language}/${event.stream}`;
        const pending = (this.partial.get(key)?.text ?? "") + event.text;
        const pieces = pending.split("\n");
        this.partial.set(key, { language, stream: event.stream, text: pieces.pop() ?? "" });
        return pieces.map((piece) => this.label(language, event.stream, piece));
      }
      case "block_end":
        return this.flush();
      case "serving":
        return [...this.flush(), "Still running (for example a server or a timer). Press Ctrl+C here, or Ctrl+Alt+K, to stop."];
      case "error": {
        if (event.kind === "interrupted") {
          this.stopped = true;
          return this.flush();
        }
        const where = event.line ? `line ${event.line}` : "the program";
        const who = event.language ? `[${event.language}] ` : "";
        const lines = [...this.flush(), `${who}error at ${where}: ${event.message}`];
        for (const frame of event.trace) {
          lines.push(`    line ${frame.line}${frame.function ? ` in ${frame.function}` : ""}`);
        }
        return lines;
      }
      case "end":
        if (event.ok) {
          return [...this.flush(), "Finished."];
        }
        return [...this.flush(), this.stopped || event.exit_code === 130 ? "Stopped." : `Stopped with exit code ${event.exit_code}.`];
    }
  }

  private label(language: string, stream: string, text: string): string {
    return stream === "stderr" ? `[${language}] (stderr) ${text}` : `[${language}] ${text}`;
  }

  private flush(): string[] {
    const lines: string[] = [];
    for (const item of this.partial.values()) {
      if (item.text) {
        lines.push(this.label(item.language, item.stream, item.text));
      }
    }
    this.partial.clear();
    return lines;
  }
}

const ANSI = {
  reset: "\x1b[0m",
  dim: "\x1b[2m",
  red: "\x1b[31m",
  green: "\x1b[32m",
  yellow: "\x1b[33m",
  blue: "\x1b[34m",
  magenta: "\x1b[35m",
  cyan: "\x1b[36m",
};

const LABEL_COLOURS: Record<string, string> = {
  python: ANSI.cyan,
  javascript: ANSI.yellow,
};

/**
 * Colours a formatted output line for a terminal: the [language] label in
 * that language's colour, errors in red, the closing line in green or red.
 * Every line keeps its text, so the meaning never depends on colour.
 */
export function colorize(line: string): string {
  const label = /^\[([a-z0-9_+#.-]+)\]( \(stderr\))? (error at .*)?/.exec(line);
  if (label) {
    const colour = LABEL_COLOURS[label[1]] ?? ANSI.magenta;
    const prefix = `[${label[1]}]`;
    const rest = line.slice(prefix.length);
    const body = label[3] || label[2] ? `${ANSI.red}${rest}${ANSI.reset}` : rest;
    return `${colour}${prefix}${ANSI.reset}${body}`;
  }
  if (line === "Finished.") {
    return `${ANSI.green}${line}${ANSI.reset}`;
  }
  if (/^(Stopped with exit code|Could not run|Nothing was run|error: |Not run: )/.test(line)) {
    return `${ANSI.red}${line}${ANSI.reset}`;
  }
  if (/^(Running |warning: |note: |Still running|Stopped\.$|    )/.test(line)) {
    return `${ANSI.dim}${line}${ANSI.reset}`;
  }
  return line;
}

/**
 * Why this file cannot run because of a missing runtime, or undefined.
 *
 * Only runtimes this file needs count: a missing C compiler does not matter
 * for a file without [c] blocks.
 */
export function runtimeProblemText(report: InspectReport): string | undefined {
  const messages = report.problems.filter((problem) => problem.kind === "runtime").map((problem) => problem.message);
  return messages.length > 0 ? [...new Set(messages)].join("\n") : undefined;
}
