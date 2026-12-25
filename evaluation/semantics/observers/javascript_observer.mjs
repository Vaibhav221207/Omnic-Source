// JavaScript observer: runs catalogue snippets in Node and describes each
// result losslessly.
//
// Protocol: reads a JSON list of {"id", "code"} from stdin, writes a JSON object
// {"runtime": {...}, "results": [{"id", "result"}]} to stdout, ASCII only.
//
// A snippet that assigns `result` is a block of statements (inside an async
// strict-mode function, so `await` works) and `result` is its value; any other
// snippet is one expression. The value is wrapped before it leaves the function,
// so a Promise is observed as a Promise, not awaited.
//
// The description is "<typeof> <util.inspect>" for a value, or
// "throws <ErrorName>" (the message is left out). Every non-ASCII UTF-16 code
// unit is written as \uXXXX, so look-alike strings never print alike.

import { inspect } from "node:util";
import { stripTypeScriptTypes } from "node:module";

// With --typescript the observer first strips type annotations the way Node 24
// runs .ts files (erasable syntax only: no enums, no namespaces with values,
// no type checking), then runs the result as JavaScript.
const TYPESCRIPT = process.argv.includes("--typescript");

const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const ASSIGNS_RESULT = /^\s*result\s*=(?!=)/m;
const INSPECT = {
  depth: null,
  breakLength: Infinity,
  maxArrayLength: Infinity,
  maxStringLength: Infinity,
  compact: true,
  sorted: false,
  getters: false,
  showHidden: false,
  customInspect: false,
};

function ascii(text) {
  let out = "";
  for (let i = 0; i < text.length; i++) {
    const unit = text.charCodeAt(i);
    out += unit < 0x7f && unit >= 0x20 ? text[i] : "\\u" + unit.toString(16).padStart(4, "0");
  }
  return out;
}

function describe(value) {
  return ascii(`${typeof value} ${inspect(value, INSPECT)}`);
}

function errorName(error) {
  if (error instanceof Error) return error.constructor.name;
  return describe(error);
}

async function runOne(code) {
  let fn;
  if (ASSIGNS_RESULT.test(code)) {
    fn = new AsyncFunction(`"use strict";\nlet result;\n${code}\n;return [result];`);
  } else {
    fn = new AsyncFunction(`"use strict";\nreturn [(\n${code}\n)];`);
  }
  try {
    const [value] = await fn();
    return describe(value);
  } catch (error) {
    return "throws " + ascii(errorName(error));
  }
}

async function compileOrRun(code) {
  try {
    return await runOne(TYPESCRIPT ? stripTypeScriptTypes(code) : code);
  } catch (error) {
    // new AsyncFunction itself throws a SyntaxError for code that does not parse.
    return "throws " + ascii(errorName(error));
  }
}

process.on("unhandledRejection", () => {});

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const cases = JSON.parse(Buffer.concat(chunks).toString("utf8"));

const realLog = console.log;
console.log = () => {};
console.error = () => {};
console.warn = () => {};
const results = [];
for (const item of cases) {
  results.push({ id: item.id, result: await compileOrRun(item.code) });
}
console.log = realLog;

const runtime = {
  language: TYPESCRIPT ? "typescript" : "javascript",
  version: process.versions.node,
  v8: process.versions.v8,
  icu: process.versions.icu,
  unicode: process.versions.unicode,
};
process.stdout.write(ascii(JSON.stringify({ runtime, results })));
