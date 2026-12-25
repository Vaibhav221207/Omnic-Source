/**
 * The shapes of the JSON that the `omnic` command prints, and checks that a
 * reply really has that shape.
 *
 * These mirror docs/CLI_INTERFACE.md. Omnic Studio contains no language
 * logic of its own: everything it shows comes from these reports.
 */

/** The interface version this extension understands. */
export const SUPPORTED_INTERFACE = 1;

export interface Language {
  name: string;
  display_name: string;
  aliases: string[];
  header: string;
  /** Ready-to-append inline tag; null for header-only languages. */
  tag: string | null;
  requirements: string;
  persistent_state: boolean;
  needs_build: boolean;
  /** False for languages used only under their own header (C). Added in 0.2. */
  detectable?: boolean;
  available: boolean;
  version: string | null;
  executable: string | null;
  problem: string | null;
  hint: string | null;
}

export interface Candidate {
  language: string;
  syntax: "ok" | "error" | "unchecked";
  message: string | null;
  possible: boolean;
  evidence: { strength: string; reason: string }[];
}

export interface Statement {
  index: number;
  start_line: number;
  end_line: number;
  region: "header" | "auto";
  header_line: number | null;
  tag_line: number | null;
  language: string | null;
  method: string | null;
  status: "resolved" | "unresolved" | "guessed" | "error";
  explicit: boolean;
  candidates: Candidate[];
  reasons: string[];
  hints: string[];
  notes: string[];
  classifier_confidence: number | null;
  excerpt: string;
}

export interface Problem {
  kind: string;
  /** "info" (added in 0.5) marks a note, such as a predicted language; it never stops a run. */
  severity: "error" | "warning" | "info";
  message: string;
  line: number;
  end_line: number;
  column: number | null;
  statement: number | null;
  details: string[];
}

export interface Header {
  line: number;
  alias: string;
  language: string | null;
  known: boolean;
}

export interface InspectReport {
  schema: string;
  omnic_version: string;
  file: string;
  mode: "strict" | "permissive";
  runnable: boolean;
  line_count: number;
  languages: Language[];
  headers: Header[];
  tags: { line: number; language: string; column: number; end_column: number }[];
  statements: Statement[];
  blocks: { index: number; language: string; start_line: number; end_line: number }[];
  problems: Problem[];
}

export interface DoctorReport {
  schema: string;
  omnic_version: string;
  interface_version: number;
  platform: string;
  /** The runtimes every file needs are present. */
  ok: boolean;
  /** Every runtime, including header-only languages' tools, is present. Added in 0.2. */
  all_available?: boolean;
  languages: Language[];
}

export interface TraceFrame {
  line: number;
  function: string;
}

export type RunEvent =
  | { event: "start"; schema: string; file: string; mode: string; blocks: number; warnings: Problem[]; notices?: Problem[] }
  | { event: "not_runnable"; schema: string; file: string; problems: Problem[] }
  | { event: "block_start"; index: number; language: string; start_line: number; end_line: number }
  /** `index` is null for output from background work, such as a server answering a request (0.6). */
  | { event: "output"; index: number | null; language: string | null; stream: "stdout" | "stderr"; text: string }
  /** The last block is done, but a runtime still has work to do, such as a server (0.6). */
  | { event: "serving"; languages: string[] }
  | { event: "block_end"; index: number; ok: boolean; seconds: number }
  | {
      event: "error";
      kind: string;
      language: string | null;
      index: number | null;
      file: string;
      line: number | null;
      column: number | null;
      message: string;
      trace: TraceFrame[];
    }
  | { event: "end"; exit_code: number; ok: boolean };

/** The reply does not follow the documented interface. */
export class InterfaceError extends Error {}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Check a schema name such as "omnic.inspect/1" against what we support. */
export function checkSchema(schema: unknown, family: string): void {
  if (typeof schema !== "string" || !schema.startsWith(family + "/")) {
    throw new InterfaceError(`Expected a ${family} report but received ${JSON.stringify(schema)}.`);
  }
  const version = Number(schema.slice(family.length + 1));
  if (version !== SUPPORTED_INTERFACE) {
    throw new InterfaceError(
      `This version of Omnic Studio understands ${family}/${SUPPORTED_INTERFACE}, ` +
        `but the installed omnic command speaks ${schema}. Update Omnic Studio or the omnic command so they match.`
    );
  }
}

function requireArrays(value: Record<string, unknown>, names: string[], what: string): void {
  for (const name of names) {
    if (!Array.isArray(value[name])) {
      throw new InterfaceError(`The ${what} report has no "${name}" list.`);
    }
  }
}

export function parseInspectReport(value: unknown): InspectReport {
  if (!isObject(value)) {
    throw new InterfaceError("The inspect report is not a JSON object.");
  }
  checkSchema(value.schema, "omnic.inspect");
  requireArrays(value, ["languages", "headers", "tags", "statements", "blocks", "problems"], "inspect");
  for (const statement of value.statements as unknown[]) {
    if (
      !isObject(statement) ||
      typeof statement.start_line !== "number" ||
      typeof statement.end_line !== "number" ||
      typeof statement.status !== "string" ||
      !Array.isArray(statement.candidates) ||
      !Array.isArray(statement.reasons)
    ) {
      throw new InterfaceError("The inspect report contains a statement with missing fields.");
    }
  }
  for (const problem of value.problems as unknown[]) {
    if (!isObject(problem) || typeof problem.line !== "number" || typeof problem.message !== "string") {
      throw new InterfaceError("The inspect report contains a problem with missing fields.");
    }
  }
  return value as unknown as InspectReport;
}

export function parseDoctorReport(value: unknown): DoctorReport {
  if (!isObject(value)) {
    throw new InterfaceError("The doctor report is not a JSON object.");
  }
  checkSchema(value.schema, "omnic.doctor");
  requireArrays(value, ["languages"], "doctor");
  return value as unknown as DoctorReport;
}

const EVENT_NAMES = new Set(["start", "not_runnable", "block_start", "output", "block_end", "serving", "error", "end"]);

/** Parse one line of `omnic run --events`. Returns undefined for a line that is not an event. */
export function parseRunEvent(line: string): RunEvent | undefined {
  let value: unknown;
  try {
    value = JSON.parse(line);
  } catch {
    return undefined;
  }
  if (!isObject(value) || typeof value.event !== "string" || !EVENT_NAMES.has(value.event)) {
    return undefined;
  }
  if (value.event === "start" || value.event === "not_runnable") {
    checkSchema(value.schema, "omnic.run");
  }
  return value as unknown as RunEvent;
}
