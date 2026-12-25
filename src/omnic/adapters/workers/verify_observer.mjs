// JavaScript and TypeScript observer for `omnic verify` (docs/VERIFY.md).
//
// Reads one JSON request per line on stdin and answers on stdout with lines
// that start with MARK, so anything the user's code prints cannot be mistaken
// for an answer. It calls functions with native values and describes results
// as typed trees before any conversion. TypeScript files are loaded by Node's
// own type stripping (erasable syntax only; types are not checked).

import { createInterface } from "node:readline";
import { pathToFileURL } from "node:url";
import { inspect } from "node:util";
import * as nodeModule from "node:module";

const MARK = "\x1eOMNIC ";
const TWO_53 = 2n ** 53n;
const MAX_DEPTH = 200;
const answer = process.stdout.write.bind(process.stdout);
const AsyncFunction = (async () => {}).constructor;
const ASSIGNS_RESULT = /^\s*result\s*(?::[^=\n]+)?=(?!=)/m;
let exportsFound = {};

const TS_REQUIREMENT = "TypeScript requires Node.js with built-in type stripping enabled; use Node.js 24 or a current Node.js 22 release (JavaScript works on Node.js 20).";

function requireTypeScript() {
  if (typeof nodeModule.stripTypeScriptTypes !== "function") throw new Error(TS_REQUIREMENT);
}

// Console output from user code goes to stderr, away from the answers.
for (const name of ["log", "info", "warn", "error", "debug", "trace", "dir", "table"]) {
  console[name] = (...items) => process.stderr.write(items.map((x) => typeof x === "string" ? x : inspect(x)).join(" ") + "\n");
}
process.on("unhandledRejection", () => {});

class Unrepresentable extends Error {}

// ------------------------------------------------------------------ inputs

function decode(value) {
  if (Array.isArray(value)) return value.map(decode);
  if (value !== null && typeof value === "object") {
    if (Object.hasOwn(value, "$v")) return decodeTag(value);
    const out = {};
    for (const [key, item] of Object.entries(value)) {
      Object.defineProperty(out, key, { value: decode(item), enumerable: true, writable: true, configurable: true });
    }
    return out;
  }
  return value;
}

function decodeTag(tag) {
  switch (tag.$v) {
    case "nan": return NaN;
    case "inf": return Infinity;
    case "-inf": return -Infinity;
    case "-0": return -0;
    case "undefined": return undefined;
    case "int": {
      const big = BigInt(tag.digits);
      if (big > TWO_53 || big < -TWO_53) {
        throw new Unrepresentable(`the integer ${tag.digits} cannot be a JavaScript number exactly`);
      }
      return Number(big);
    }
    case "bigint": return BigInt(tag.digits);
    case "float": return Number(tag.text);
    case "tuple": return tag.items.map(decode);
    case "map": return new Map(tag.entries.map(([k, v]) => [decode(k), decode(v)]));
    case "set": return new Set(tag.items.map(decode));
    case "bytes": return Uint8Array.from(Buffer.from(tag.hex, "hex"));
    case "decimal": throw new Unrepresentable("JavaScript has no exact decimal type");
    case "datetime": throw new Unrepresentable("JavaScript has no date-time without a time zone");
    case "date": throw new Unrepresentable("JavaScript has no date without a time");
    default: throw new Unrepresentable(`unknown tagged value ${JSON.stringify(tag.$v)}`);
  }
}

// ------------------------------------------------------------------ results

function floatTree(value) {
  const view = new DataView(new ArrayBuffer(8));
  view.setFloat64(0, value);
  let bits = "";
  for (let i = 0; i < 8; i++) bits += view.getUint8(i).toString(16).padStart(2, "0");
  return { k: "float", bits, text: Object.is(value, -0) ? "-0" : String(value), ambiguous: true };
}

function textTree(value) {
  if (value.isWellFormed()) return { k: "str", v: value };
  return { k: "str", cps: Array.from(value, (c) => c.codePointAt(0)) };
}

function opaque(value, why) {
  const type = value === null ? "null" : typeof value === "object" ? (value.constructor?.name ?? "Object") : typeof value;
  return { k: "opaque", type, why };
}

function fields(value, seen, depth) {
  return Object.keys(value).map((key) => [key, encode(value[key], seen, depth + 1)]);
}

function encode(value, seen = new Set(), depth = 0) {
  if (depth > MAX_DEPTH) return opaque(value, "nested too deeply");
  switch (typeof value) {
    case "undefined": return { k: "undefined" };
    case "boolean": return { k: "bool", v: value };
    case "number": return floatTree(value);
    case "bigint": return { k: "int", v: value.toString(), form: "bigint" };
    case "string": return textTree(value);
    case "symbol":
    case "function": return opaque(value, "functions and symbols cannot be compared");
  }
  if (value === null) return { k: "null" };
  if (seen.has(value)) return opaque(value, "cyclic value");
  const inner = new Set(seen).add(value);
  if (Array.isArray(value)) {
    const items = [];
    for (let i = 0; i < value.length; i++) items.push(i in value ? encode(value[i], inner, depth + 1) : { k: "hole" });
    return { k: "list", items };
  }
  if (value instanceof Uint8Array) return { k: "bytes", hex: Buffer.from(value).toString("hex"), form: value.constructor.name };
  if (value instanceof ArrayBuffer) return { k: "bytes", hex: Buffer.from(value).toString("hex"), form: "ArrayBuffer" };
  if (value instanceof Map) {
    return { k: "map", form: "Map", entries: [...value].map(([k, v]) => [encode(k, inner, depth + 1), encode(v, inner, depth + 1)]) };
  }
  if (value instanceof Set) return { k: "set", form: "Set", items: [...value].map((v) => encode(v, inner, depth + 1)) };
  if (value instanceof Date) {
    const ms = value.getTime();
    return Number.isNaN(ms) ? { k: "instant", us: null, text: "Invalid Date" }
      : { k: "instant", us: (BigInt(ms) * 1000n).toString(), text: value.toISOString() };
  }
  if (Object.getOwnPropertySymbols(value).length) return opaque(value, "symbol keys cannot be compared");
  const proto = Object.getPrototypeOf(value);
  if (proto === Object.prototype || proto === null) return { k: "map", form: "object", entries: fields(value, inner, depth).map(([k, v]) => [{ k: "str", v: k }, v]) };
  if (value instanceof Error) {
    return { k: "object", type: value.name, fields: [["message", textTree(String(value.message))], ...fields(value, inner, depth)] };
  }
  if (value instanceof Promise || value instanceof RegExp || value instanceof WeakMap || value instanceof WeakSet
      || value instanceof Number || value instanceof String || value instanceof Boolean || ArrayBuffer.isView(value)) {
    return opaque(value, "no comparable state");
  }
  return { k: "object", type: value.constructor?.name ?? "Object", fields: fields(value, inner, depth) };
}

function errorTree(error) {
  if (error instanceof Error) return { k: "error", name: error.name, message: String(error.message) };
  return { k: "error", name: `thrown ${typeof error}`, message: typeof error === "string" ? error : inspect(error) };
}

function show(value) {
  let text;
  try { text = inspect(value, { depth: 6, breakLength: Infinity }); } catch (e) { text = `<inspect failed: ${e?.name}>`; }
  return text.length <= 2000 ? text : text.slice(0, 2000) + "...";
}

// ------------------------------------------------------------------ requests

async function load(path) {
  const typescript = /\.[cm]?ts$/i.test(path);
  if (typescript) requireTypeScript();
  let ns;
  try {
    ns = await import(pathToFileURL(path).href);
  } catch (error) {
    if (typescript && error?.code === "ERR_UNKNOWN_FILE_EXTENSION") throw new Error(TS_REQUIREMENT);
    throw error;
  }
  exportsFound = {};
  const fallback = ns.default;
  if (fallback && typeof fallback === "object") {
    for (const [name, item] of Object.entries(fallback)) if (typeof item === "function") exportsFound[name] = item;
  }
  for (const [name, item] of Object.entries(ns)) {
    if (typeof item === "function") exportsFound[name] = item;
  }
  return { functions: Object.keys(exportsFound) };
}

async function run(thunk, args) {
  const before = args.map((a) => encode(a));
  let awaited = false;
  let tree;
  let text;
  try {
    let result = thunk();
    if (result !== null && (typeof result === "object" || typeof result === "function") && typeof result.then === "function") {
      awaited = true;
      result = await result;
    }
    tree = encode(result);
    text = show(result);
  } catch (error) {
    tree = errorTree(error);
    text = error instanceof Error ? `${error.name}: ${error.message}` : show(error);
  }
  return { result: tree, awaited, text, args_before: before, args_after: args.map((a) => encode(a)) };
}

async function call(request) {
  let args;
  try {
    args = request.args.map(decode);
  } catch (error) {
    if (error instanceof Unrepresentable) return { unrepresentable: error.message };
    throw error;
  }
  const fn = exportsFound[request.function];
  if (typeof fn !== "function") return { failure: `no exported function ${JSON.stringify(request.function)}` };
  return run(() => fn(...args), args);
}

async function evaluate(request) {
  if (request.typescript) requireTypeScript();
  let code = request.code;
  let fn;
  try {
    if (request.typescript) code = nodeModule.stripTypeScriptTypes(code);
    fn = ASSIGNS_RESULT.test(code)
      ? new AsyncFunction(`"use strict";\nlet result;\n${code}\n;return [result];`)
      : new AsyncFunction(`"use strict";\nreturn [(\n${code}\n)];`);
  } catch (error) {
    return { result: errorTree(error), awaited: false, text: "", args_after: [] };
  }
  try {
    const [value] = await fn();
    return run(() => value, []);
  } catch (error) {
    return { result: errorTree(error), awaited: false, text: "", args_after: [] };
  }
}

const runtime = { language: "javascript", version: process.versions.node, unicode: process.versions.unicode };

for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
  if (!line.trim()) continue;
  const request = JSON.parse(line);
  let reply;
  try {
    if (request.op === "load") reply = { ...(await load(request.path)), runtime: { ...runtime, language: request.path.match(/\.[cm]?ts$/) ? "typescript" : "javascript" } };
    else if (request.op === "call") reply = await call(request);
    else if (request.op === "eval") reply = await evaluate(request);
    else reply = { failure: `unknown request ${JSON.stringify(request.op)}` };
  } catch (error) {
    reply = { failure: error instanceof Error ? `${error.name}: ${error.message}` : String(error) };
  }
  answer(MARK + JSON.stringify(reply) + "\n");
}
