'use strict';
/*
 * JavaScript worker: runs the JavaScript blocks of one Omnic program in Node.js.
 *
 * It reads one JSON request per line from standard input and writes replies
 * to standard output, each prefixed with a secret token (see omnic/protocol.py).
 * Blocks run in Node's global scope, one after another, so variables and
 * functions from one block are still there in the next.
 *
 * A block may use `await` at the top level; it then finishes when the awaited
 * work does. Work started in the background (servers, timers) keeps going
 * after its block. When the last block of the program has run, Omnic sends
 * "finish"; this worker then reports "drained" once nothing is left to do.
 */
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const util = require('util');
const net = require('net');
const { createRequire } = require('module');
const { Console } = require('console');
const { Writable } = require('stream');
const { compile } = require('./javascript_checker.cjs');

const PROTOCOL_VERSION = 1;
const MAX_DEPTH = 64;
const TOKEN = process.env.OMNIC_WORKER_TOKEN || '';
delete process.env.OMNIC_WORKER_TOKEN;

function writeAll(text) {
  const data = Buffer.from(text, 'utf8');
  let offset = 0;
  while (offset < data.length) {
    try {
      offset += fs.writeSync(1, data, offset);
    } catch (error) {
      if (error.code !== 'EAGAIN') throw error;
    }
  }
}

// With a direct channel to another runtime, Omnic keeps the two runtimes'
// output in order using these (see omnic/ordering.py).
let sentDirectly = null; // language -> calls sent to it over the direct channel
let outputsSent = 0; // output events sent to Omnic
const noted = new Map(); // language -> the highest output count it has told us
let follows = null; // what to put on our next event: language -> output count

function noteSeen(language, count) {
  if (count <= (noted.get(language) || 0)) return;
  noted.set(language, count);
  follows = Object.assign(follows || {}, { [language]: count });
}

function send(message) {
  // So that Omnic can have the other runtime start these calls before its next block.
  if (message.event === 'result' && sentDirectly) message.sent = sentDirectly;
  if (follows) {
    message.after = follows;
    follows = null;
  }
  writeAll(TOKEN + JSON.stringify(message) + '\n');
}

// ----- capturing console output ----------------------------------------------

let currentId = 0;

function emitOutput(stream, chunk) {
  const text = typeof chunk === 'string' ? chunk : Buffer.from(chunk).toString('utf8');
  if (!text) return;
  outputsSent++;
  send({ event: 'output', id: currentId, stream, text });
}

function captureStream(name) {
  return new Writable({
    decodeStrings: false,
    write(chunk, _encoding, done) {
      emitOutput(name, chunk);
      done();
    },
  });
}

globalThis.console = new Console({
  stdout: captureStream('stdout'),
  stderr: captureStream('stderr'),
  colorMode: false,
});
for (const name of ['stdout', 'stderr']) {
  process[name].write = (chunk, encoding, callback) => {
    emitOutput(name, chunk);
    const done = typeof encoding === 'function' ? encoding : callback;
    if (typeof done === 'function') done();
    return true;
  };
}

// ----- exit requests ---------------------------------------------------------

class ExitRequest extends Error {
  constructor(code) {
    super('exit');
    this.exitCode = code;
  }
}
const realExit = process.exit.bind(process);
process.exit = (code) => {
  throw new ExitRequest(code);
};

// ----- shared data -----------------------------------------------------------

class SharedError extends Error {}

const HANDLE_KEY = '$omnic_handle';

// ----- live handles: objects that stay in their own language -----------------
// live(x) shares x as a handle instead of a copy. A handle travels as
// {"$omnic_handle": <number>, "owner": "javascript"}; this program keeps the
// object in `owned`, and another language uses it through a stand-in that
// sends each use back here. Once made live, an object is always shared as a handle.

class Live {
  constructor(target) { this.target = target; }
}

const owned = new Map(); // handle number -> an object of this program
const numbers = new Map(); // object -> its handle number
const handleRefs = new WeakMap(); // stand-in -> the handle it stands for
const standIns = new Map(); // "owner number" -> stand-in, so one object has one stand-in here
let nextHandle = 1;

const isHandle = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
  && Object.keys(value).length === 2 && Number.isSafeInteger(value[HANDLE_KEY]) && value[HANDLE_KEY] >= 0
  && typeof value.owner === 'string' && value.owner !== '';

function own(target) {
  let number = numbers.get(target);
  if (number === undefined) {
    number = nextHandle++;
    owned.set(number, target);
    numbers.set(target, number);
  }
  return { [HANDLE_KEY]: number, owner: 'javascript' };
}

/** The handle `value` travels as, or null if it travels as a copy. */
function liveRef(value) {
  if (value instanceof Live) return liveRef(value.target) || own(value.target);
  const ref = handleRefs.get(value);
  if (ref) return { [HANDLE_KEY]: ref[HANDLE_KEY], owner: ref.owner };
  if (numbers.has(value)) return own(value);
  return null;
}

/** Turn the handles in freshly decoded data into objects (ours) or stand-ins. */
function revive(value) {
  if (value === null || typeof value !== 'object') return value;
  if (Array.isArray(value)) {
    for (let index = 0; index < value.length; index++) value[index] = revive(value[index]);
    return value;
  }
  if (has(value, HANDLE_KEY) && isHandle(value)) {
    if (value.owner === 'javascript') {
      if (!owned.has(value[HANDLE_KEY])) throw new SharedError('a live handle points to a JavaScript object that does not exist.');
      return owned.get(value[HANDLE_KEY]);
    }
    const key = value.owner + ' ' + value[HANDLE_KEY];
    let standIn = standIns.get(key);
    if (!standIn) {
      standIn = makeStandIn(value);
      standIns.set(key, standIn);
      handleRefs.set(standIn, value);
    }
    return standIn;
  }
  for (const key of Object.keys(value)) value[key] = revive(value[key]);
  return value;
}

function live(target) {
  if (target === null || target === undefined || typeof target !== 'object' && typeof target !== 'function') return target;
  if (target instanceof Live || handleRefs.has(target)) return target;
  return new Live(target);
}
live.value = (target) => {
  if (target instanceof Live) target = target.target;
  if (handleRefs.has(target)) return useHandle(target, 'value', null, []);
  return JSON.parse(JSON.stringify(cleanShared(target, [], new Set(), true)));
};
Object.defineProperty(globalThis, 'live', { value: live, enumerable: false, configurable: true, writable: true });

// What the value being checked is called in messages: "shared" for shared
// data, or a phrase such as "argument 1 of python.total" during a call.
let rootName = 'shared';

function pathText(parts) {
  return rootName + parts.map((part) => '[' + JSON.stringify(part) + ']').join('');
}

/** Check one value passed in a call, naming it `what` in any message. */
function cleanValue(value, what) {
  rootName = what;
  try {
    return cleanShared(value, [], new Set());
  } finally {
    rootName = 'shared';
  }
}

/** Return a JSON-safe copy of a shared value or throw SharedError. */
function cleanShared(value, parts, open, copy = false) {
  const where = pathText(parts);
  if (value === null) return null;
  if (typeof value === 'object' || typeof value === 'function') {
    const ref = copy ? null : liveRef(value);
    if (ref) return ref;
    if (value instanceof Live) value = value.target;
  }
  switch (typeof value) {
    case 'boolean':
      return value;
    case 'string':
      if (/\p{Cs}/u.test(value)) throw new SharedError(where + ' contains text that is not valid Unicode.');
      return value;
    case 'number':
      if (!Number.isFinite(value)) throw new SharedError(where + ' is ' + value + '; only finite numbers can be shared.');
      if (Number.isInteger(value) && !Number.isSafeInteger(value)) {
        throw new SharedError(where + ' is ' + value + ', which is too large to share exactly; whole numbers must be between -(2**53 - 1) and 2**53 - 1.');
      }
      return value;
    case 'undefined':
      throw new SharedError(where + ' is undefined, which cannot be shared. Use null for "no value", or delete the entry.');
    case 'object':
      break;
    default:
      throw new SharedError(where + ' is a ' + typeof value + ', which cannot be shared. Use text, numbers, booleans, null, arrays, or plain objects.');
  }
  if (parts.length >= MAX_DEPTH) throw new SharedError(where + ' is nested more than ' + MAX_DEPTH + ' levels deep.');
  if (open.has(value)) throw new SharedError(where + ' contains itself; circular data cannot be shared.');
  open.add(value);
  try {
    if (Array.isArray(value)) {
      const copy = [];
      for (let index = 0; index < value.length; index++) {
        if (!(index in value)) throw new SharedError(where + ' has an empty slot at position ' + index + '; arrays with holes cannot be shared.');
        copy.push(cleanShared(value[index], parts.concat(index), open));
      }
      return copy;
    }
    const prototype = Object.getPrototypeOf(value);
    if (prototype !== Object.prototype && prototype !== null) {
      const kind = (value.constructor && value.constructor.name) || 'special';
      throw new SharedError(where + ' is a ' + kind + ' object, which cannot be shared. Use text, numbers, booleans, null, arrays, or plain objects.');
    }
    if (Object.getOwnPropertySymbols(value).length) throw new SharedError(where + ' has a symbol key; shared keys must be text.');
    if (has(value, HANDLE_KEY)) {
      throw new SharedError(where + ' has the key "' + HANDLE_KEY + '", which Omnic keeps for live handles. Use live(...) to share an object, or another key name.');
    }
    const copy = {};
    for (const key of Object.getOwnPropertyNames(value)) {
      if (/\p{Cs}/u.test(key)) throw new SharedError(where + ' has a key that is not valid Unicode.');
      const property = Object.getOwnPropertyDescriptor(value, key);
      if (property.get || property.set) throw new SharedError(pathText(parts.concat(key)) + ' is a getter or setter, which cannot be shared.');
      if (!property.enumerable) throw new SharedError(pathText(parts.concat(key)) + ' is a hidden (non-enumerable) property, which cannot be shared.');
      Object.defineProperty(copy, key, {
        value: cleanShared(property.value, parts.concat(key), open),
        enumerable: true, writable: true, configurable: true,
      });
    }
    return copy;
  } finally {
    open.delete(value);
  }
}

let currentShared = {};
// A fixed global: `shared = {...}` works, while `let shared` or `const shared`
// is rejected by JavaScript itself, so a block cannot hide the container.
Object.defineProperty(globalThis, 'shared', {
  get() { return currentShared; },
  set(value) { currentShared = value; },
  enumerable: true,
  configurable: false,
});

// ----- running blocks --------------------------------------------------------

function escapeRegExp(text) {
  return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

/** Build the protocol `error` object for something thrown by user code. */
function describeFailure(thrown, file, fallbackLine) {
  if (thrown instanceof ExitRequest) {
    return {
      kind: 'exit',
      message: 'The block asked Node.js to exit (status ' + (thrown.exitCode === undefined ? 0 : thrown.exitCode) + '). Omnic stops the program here.',
      line: fallbackLine,
    };
  }
  const failure = { kind: 'runtime', message: '', line: fallbackLine, trace: [] };
  const hasStack = thrown !== null && typeof thrown === 'object' && typeof thrown.stack === 'string';
  if (!hasStack) {
    failure.message = 'Uncaught ' + util.inspect(thrown, { depth: 2, breakLength: 120 });
    return failure;
  }
  failure.message = (thrown.name || 'Error') + ': ' + thrown.message;
  const location = new RegExp(escapeRegExp(file) + ':(\\d+)(?::(\\d+))?');
  let found = false;
  let stack = thrown.stack.split('\n');
  // A syntax error names its place above the message; anything else only in
  // its frames, and the message itself may mention other lines of the file.
  if (thrown.name !== 'SyntaxError') stack = stack.filter((line) => /^\s*at /.test(line));
  for (const stackLine of stack) {
    const match = location.exec(stackLine);
    if (!match) continue;
    const line = Number(match[1]);
    if (!found) {
      found = true;
      failure.line = line;
      if (match[2]) failure.column = Number(match[2]);
    }
    const named = /^\s*at (?:async )?([^\s(]+) \(/.exec(stackLine);
    if (/^\s*at /.test(stackLine)) failure.trace.push({ line, function: named ? named[1] : '' });
  }
  failure.trace.reverse(); // outermost call first, like Python tracebacks
  if (failure.line === null) delete failure.line;
  return failure;
}

// ----- plain variables shared with the other language ---------------------------

const IDENTIFIER = /^[A-Za-z_$][\w$]*$/;
// name -> JSON text last sent or received, or the object itself when it cannot cross
const lastSeen = new Map();
// name -> the object that text came from, to tell "changed" from "replaced"
const held = new Map();
const GONE = Symbol('gone');
let crossing = [];
let baseline = {}; // block-start versions, even for names we only write
let inBlock = false;
// A report to Omnic does not mean that the other worker has the value.
const versions = new Map();
const replacedAt = new Map();
const peerVersions = new Map();
const reported = new Map();
const problems = new Map();

// Reading and writing a variable by name needs a script. Each is compiled once,
// because compiling costs more than the rest of a hand-over.
const scripts = new Map();
function evaluate(source) {
  let script = scripts.get(source);
  if (!script) scripts.set(source, (script = new vm.Script(source)));
  return script.runInThisContext();
}

const has = (object, key) => Object.prototype.hasOwnProperty.call(object, key);
const isRecord = (value) => value !== null && typeof value === 'object' && !Array.isArray(value)
  && (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null);
const isContainer = (value) => Array.isArray(value) || isRecord(value);
const compatible = (a, b) => (Array.isArray(a) && Array.isArray(b)) || (isRecord(a) && isRecord(b));

function sameValue(old, next) {
  if (old === next) return true;
  if (!compatible(old, next)) return false;
  if (Array.isArray(old)) {
    if (old.length !== next.length) return false;
    for (let index = 0; index < old.length; index++) {
      if (!sameValue(old[index], next[index])) return false;
    }
    return true;
  }
  const keys = Object.keys(next);
  return Object.keys(old).length === keys.length
    && keys.every((key) => has(old, key) && sameValue(old[key], next[key]));
}

/** `next`, reusing the objects inside `old` that did not change. */
function keepUnchanged(old, next) {
  if (sameValue(old, next)) return old;
  if (Array.isArray(old) && Array.isArray(next)) {
    return next.map((item, index) => (index < old.length ? keepUnchanged(old[index], item) : item));
  }
  if (isRecord(old) && isRecord(next)) {
    return Object.fromEntries(Object.keys(next).map(
      (key) => [key, has(old, key) ? keepUnchanged(old[key], next[key]) : next[key]]));
  }
  return next;
}

/** Give `target` the contents of `next`, so other names for it see them too. */
function updateInPlace(name, target, next) {
  if (Object.isFrozen(target)) {
    throw new SharedError('`' + name + '` is frozen in JavaScript, so the change from another language cannot be stored in it.');
  }
  if (Array.isArray(target)) {
    target.length = next.length;
    for (let index = 0; index < next.length; index++) target[index] = next[index];
    return;
  }
  for (const key of Object.keys(target)) {
    if (!has(next, key)) delete target[key];
  }
  for (const key of Object.keys(next)) {
    Object.defineProperty(target, key, { value: next[key], enumerable: true, writable: true, configurable: true });
  }
}

/**
 * Assigning through the global scope updates a top-level `let` or `var` in an
 * earlier block, or creates a global; a `const` cannot be assigned, which is
 * reported clearly.
 */
function assign(name, value) {
  globalThis.__omnicValue = value;
  try {
    evaluate(name + ' = globalThis.__omnicValue;');
  } catch (thrown) {
    if (thrown instanceof TypeError && /constant/i.test(thrown.message)) {
      throw new SharedError('`' + name + '` is declared with const in JavaScript, so the new value from another language cannot be stored in it. Declare it with let instead of const.');
    }
    throw new SharedError('`' + name + '` could not be updated in JavaScript: ' + (thrown && thrown.message));
  } finally {
    delete globalThis.__omnicValue;
  }
}

/**
 * Set the variables the other language changed. A name in `in_place` was
 * changed, not replaced, so the array or object JavaScript already has is
 * updated. `same` lists names that are one object in the other language.
 */
function applyImports(request) {
  const incoming = request.versions || {};
  for (const name of Object.keys(request.imports || incoming)) {
    peerVersions.set(name, Math.max(incoming[name], peerVersions.get(name) || 0));
  }
  const applied = new Set();
  const rebound = new Set();
  for (const [name, value] of Object.entries(request.imports || request.names || {})) {
    const version = incoming[name];
    const previous = versions.get(name) || 0;
    if (version <= previous) continue; // late answer or a block prepared before a callback
    const replaced = request.replaced[name];
    if (!IDENTIFIER.test(name)) throw new SharedError('`' + name + '` is not a valid JavaScript name.');
    let old;
    let exists = true;
    try { old = evaluate(name); } catch (_) { exists = false; }
    let next = exists ? keepUnchanged(old, value) : value;
    const text = JSON.stringify(next); // decoded data, so no need to check it again
    if (request._handles) next = revive(next);
    if (compatible(old, next) && previous >= replaced) {
      if (next !== old) updateInPlace(name, old, next);
    } else if (!exists || compatible(old, next) || next !== old) {
      // Replaced over there, so a new object here too.
      if (compatible(old, next) && next === old) next = Array.isArray(old) ? old.slice() : { ...old };
      assign(name, next);
      rebound.add(name);
    }
    const current = evaluate(name);
    held.set(name, current);
    lastSeen.set(name, text);
    applied.add(name);
    versions.set(name, version);
    replacedAt.set(name, replaced);
    problems.delete(name);
    if (request.imports) reported.set(name, version);
  }
  for (const group of request.same || []) {
    if (!group.some(name => applied.has(name))) continue;
    if (group.some(name => !held.has(name) || versions.get(name) > incoming[name])) continue;
    // If b = a, keep a (and its other local aliases) intact.
    const first = evaluate(group.find(name => !rebound.has(name)) || group[0]);
    for (const name of group) {
      if (evaluate(name) !== first) assign(name, first);
      held.set(name, first);
    }
  }
}

/** Give each newly observed local change a version, without sending it. */
function snapshot(wanted) {
  const names = {};
  const unshared = {};
  const inPlace = [];
  const objects = new Map(); // object -> the names that refer to it
  // A name that had a value and now has none must not leave the old one behind.
  const gone = (name, type) => {
    if (type === 'deleted' && !lastSeen.has(name)) return;
    if (lastSeen.get(name) === GONE) return;
    lastSeen.set(name, GONE);
    held.delete(name);
    unshared[name] = { type, message: name + (type === 'deleted' ? ' was deleted.' : ' is undefined.') };
  };
  for (const name of wanted) {
    if (!IDENTIFIER.test(name)) continue;
    let value;
    try {
      value = evaluate(name);
    } catch (_) {
      gone(name, 'deleted'); // or not defined yet, which `gone` ignores
      continue;
    }
    if (value === undefined) {
      gone(name, 'undefined');
      continue;
    }
    let clean;
    try {
      clean = cleanValue(value, name);
    } catch (error) {
      if (!(error instanceof SharedError)) throw error;
      held.delete(name);
      if (lastSeen.get(name) !== value) {
        lastSeen.set(name, value);
        const kind = typeof value === 'function' ? 'function'
          : (value && value.constructor && value.constructor.name) || typeof value;
        unshared[name] = { type: kind, message: error.message };
      }
      continue;
    }
    const text = JSON.stringify(clean);
    const container = isContainer(value);
    const sameObject = held.has(name) && held.get(name) === value;
    const replaced = container && held.has(name) && !sameObject;
    if (lastSeen.get(name) !== text || replaced) {
      lastSeen.set(name, text);
      names[name] = clean;
      if (container && sameObject) inPlace.push(name);
    }
    held.set(name, value);
    if (container) objects.set(value, (objects.get(value) || []).concat(name));
  }
  const same = [...objects.values()].filter((group) => group.length > 1);
  for (const name of [...Object.keys(names), ...Object.keys(unshared)]) {
    // One round per change. Odd versions break ties with Python's even ones.
    const previous = Math.max(versions.get(name) || 0, has(baseline, name) ? baseline[name] : 0);
    versions.set(name, (Math.floor(previous / 2) + 1) * 2 + 1);
    if (!inPlace.includes(name)) replacedAt.set(name, versions.get(name));
    if (has(unshared, name)) problems.set(name, unshared[name]);
    else problems.delete(name);
  }
  return { names, unshared, inPlace, same };
}

/** Report only changes the chosen recipient has not seen. */
function collectExports(forCall = false) {
  const { names, unshared, inPlace, same } = snapshot(crossing);
  if (forCall && problems.size) {
    const [name, problem] = problems.entries().next().value;
    throw new SharedError('Cannot share `' + name + '` at this call: ' + problem.message);
  }
  const known = forCall ? peerVersions : reported;
  for (const [name, version] of versions) {
    if (version > (known.get(name) || 0) && !has(names, name)) {
      if (problems.has(name)) unshared[name] = problems.get(name);
      else names[name] = JSON.parse(lastSeen.get(name));
    }
  }
  const fields = { names, versions: Object.fromEntries(versions), replaced: Object.fromEntries(replacedAt), same };
  if (!forCall) {
    const both = [];
    for (const [name, version] of versions) {
      reported.set(name, version);
      if (peerVersions.get(name) === version) both.push(name);
    }
    Object.assign(fields, { unshared, in_place: inPlace, both });
  }
  return fields;
}

function receiveChanges(message, answer = false) {
  if (!message.versions) return;
  // A callback may have written while a promise was pending. Compare that
  // write too, before an incoming value can overwrite it.
  const incoming = Object.keys(message.names);
  if (incoming.length) snapshot(incoming);
  applyImports(message);
  if (answer && !inBlock) {
    // A server or timer may call after the last block of the file.
    const report = collectExports();
    if (Object.keys(report.names).length || Object.keys(report.unshared).length) {
      send({ event: 'names', ...report });
    }
  }
}

let programFile = null;
let programName = '<omnic>'; // the file name as it appears in stack traces

function runBlock(request) {
  currentId = request.id;
  crossing = request.exports || [];
  baseline = request.versions || {};
  inBlock = true;
  currentShared = request._handles ? revive(request.store) : request.store;
  try {
    applyImports(request);
  } catch (error) {
    if (!(error instanceof SharedError)) throw error;
    send({ event: 'result', id: request.id, ok: false, error: { kind: 'shared', message: error.message, line: request.line } });
    return;
  }
  if (programFile === null) {
    programName = request.file;
    programFile = path.resolve(request.file);
    globalThis.require = createRequire(path.join(path.dirname(programFile), '__omnic__.cjs'));
    globalThis.__filename = programFile;
    globalThis.__dirname = path.dirname(programFile);
  }
  const fail = (thrown) => {
    send({ event: 'result', id: request.id, ok: false, error: describeFailure(thrown, request.file, request.line) });
  };
  let completion;
  let isAsync = false;
  try {
    // lineOffset makes Node report original file line numbers.
    const compiled = compile(request.code, { filename: request.file, lineOffset: request.line - 1 });
    isAsync = compiled.isAsync;
    completion = compiled.script.runInThisContext();
    if (isAsync) completion = completion(); // the script gave back the async function
  } catch (thrown) {
    fail(thrown);
    return;
  }
  if (isAsync) {
    // The block used `await`: it is done when its promise settles.
    Promise.resolve(completion).then(() => finishBlock(request), fail);
    return;
  }
  finishBlock(request);
}

function finishBlock(request) {
  let store;
  try {
    const value = currentShared;
    const plain = value !== null && typeof value === 'object' && !Array.isArray(value);
    if (!plain) throw new SharedError('`shared` must stay a plain object, but it is now ' + (value === null ? 'null' : Array.isArray(value) ? 'an array' : 'a ' + typeof value) + '.');
    store = cleanShared(value, [], new Set());
  } catch (error) {
    if (!(error instanceof SharedError)) throw error;
    send({ event: 'result', id: request.id, ok: false, error: { kind: 'shared', message: error.message, line: request.line } });
    return;
  }
  send({ event: 'result', id: request.id, ok: true, store, ...collectExports() });
  inBlock = false;
}

// ----- calls between languages -------------------------------------------------

const waiting = new Map(); // call id -> { resolve, reject, site, link, language, what, whole }
let nextCall = 1;
let serving = 0; // calls from other languages being handled right now

/**
 * Send a call to another language and give back a promise of its answer.
 * `request` has `name` and `args`, and for the use of a live object also
 * `handle` and `use`. `site` is made where the program called, so that a
 * failure is reported at that line. With `whole`, the promise gives
 * { value, callable } instead of the value.
 */
function callOut(language, request, what, site, whole = false) {
  let entry;
  const promise = new Promise((resolve, reject) => {
    let cleaned;
    try {
      cleaned = request.args.map((value, index) => cleanValue(value, 'argument ' + (index + 1) + ' of ' + what));
    } catch (error) {
      reject(error);
      return;
    }
    if (crossing.length) {
      try {
        Object.assign(request, collectExports(true));
      } catch (error) {
        site = site || new Error();
        site.message = error.message;
        reject(site);
        return;
      }
    }
    const id = nextCall++;
    // Calls go straight to the other runtime once it is connected, but not
    // while an earlier one is still going through Omnic: it could be passed.
    const link = (!relayed.get(language) && links.get(language)) || null;
    entry = { resolve, reject, site, link, language, what, whole };
    waiting.set(id, entry);
    keepListening();
    // Each request belongs to this call alone. Reuse it for the wire message.
    const message = request;
    message.call = id;
    message.args = cleaned;
    if (link) {
      link.calls.add(id);
      message.op = 'call';
      linkSend(link, message);
      sentDirectly = sentDirectly || {};
      sentDirectly[language] = (sentDirectly[language] || 0) + 1;
    } else {
      relayed.set(language, (relayed.get(language) || 0) + 1);
      send(Object.assign(message, { event: 'call', target: language }));
    }
  });
  // The promise executor sends synchronously. Capture the caller's line
  // while the other runtime works, before any reply can run on this loop.
  if (entry && !entry.site) entry.site = new Error();
  return promise;
}

/**
 * Another language, as seen from JavaScript: `await python.name(arguments)`.
 *
 * The call goes straight to the other runtime over the direct channel once it
 * is connected, and through Omnic otherwise; either way the function runs
 * there and what it returns comes back. Arguments and results are copied and
 * must be values that can be shared. Calls always return a promise.
 */
function peer(language) {
  return new Proxy({}, {
    get(_target, name) {
      // `then` must stay undefined, or `await python` would treat this as a promise.
      if (typeof name !== 'string' || name === 'then') return undefined;
      return (...args) => callOut(language, { name, args }, language + '.' + name);
    },
  });
}
for (const language of (process.env.OMNIC_PEERS || '').split(',').filter(Boolean)) {
  Object.defineProperty(globalThis, language, { value: peer(language), enumerable: false, configurable: true, writable: true });
}
delete process.env.OMNIC_PEERS;

/** What a use of a live object is called in messages. */
function useName(ref, name) {
  const owner = ref.owner === 'python' ? 'Python' : ref.owner === 'javascript' ? 'JavaScript' : ref.owner;
  return (name ? name + ' of ' : '') + 'a live ' + owner + ' object';
}

/** Read, change, call or copy (`use`) an object of another language. */
function useHandle(standIn, use, name, args, site = new Error()) {
  const ref = handleRefs.get(standIn);
  const handle = { [HANDLE_KEY]: ref[HANDLE_KEY], owner: ref.owner };
  return callOut(ref.owner, { name: name || '', args, handle, use }, useName(ref, name), site, true)
    // A method comes back as a plain function: a member is awaitable, and a
    // promise that settles with something awaitable would read it again.
    .then((answer) => (answer.callable ? (...more) => useHandle(standIn, 'call', name, more) : answer.value));
}

/**
 * `handle.name`: a function that calls the member, and that reads it when
 * awaited, so both `await handle.add(1)` and `await handle.total` work.
 */
function memberOf(standIn, name) {
  const member = (...args) => useHandle(standIn, 'call', name, args);
  member.then = (onValue, onError) => useHandle(standIn, 'get', name, []).then(onValue, onError);
  return member;
}

/** An object of another language, used from JavaScript. */
function makeStandIn() {
  const standIn = new Proxy(function standIn() {}, {
    get(_target, name) {
      // `then` must stay undefined, or `await handle` would wait for ever.
      if (typeof name !== 'string' || name === 'then') return undefined;
      return memberOf(standIn, name);
    },
    set(_target, name, value) {
      if (typeof name !== 'string') return false;
      // Sent at once; a later use of the object comes after it. A failure is
      // reported like any promise that nobody waited for.
      useHandle(standIn, 'set', name, [value]);
      return true;
    },
    apply(_target, _this, args) {
      return useHandle(standIn, 'call', null, args);
    },
  });
  return standIn;
}

function takeAnswer(reply) {
  const entry = waiting.get(reply.call);
  if (!entry) return;
  waiting.delete(reply.call);
  if (entry.link) entry.link.calls.delete(reply.call);
  else relayed.set(entry.language, relayed.get(entry.language) - 1);
  if (crossing.length) {
    try {
      receiveChanges(reply, true);
    } catch (error) {
      entry.site.message = error.message;
      entry.reject(entry.site);
      stopListeningIfIdle();
      return;
    }
  }
  if (reply.ok) {
    let value = reply.value;
    try {
      if (reply._handles) value = revive(value);
    } catch (error) {
      entry.site.message = error.message;
      entry.reject(entry.site);
      stopListeningIfIdle();
      return;
    }
    entry.resolve(entry.whole ? { value, callable: reply.callable === true } : value);
  }
  else {
    entry.site.message = reply.error.message;
    entry.reject(entry.site);
  }
  stopListeningIfIdle();
}

/** The answer for a value that leaves this program: a copy, or a handle if it cannot be copied. */
function answerValue(value, what) {
  try {
    return cleanValue(value === undefined ? null : value, 'the value of ' + what);
  } catch (error) {
    if (!(error instanceof SharedError) || value === null || (typeof value !== 'object' && typeof value !== 'function')) throw error;
    return own(value);
  }
}

/** Read, change, call or copy one of this program's live objects for another language. */
async function useOwned(request) {
  const what = useName(request.handle, request.name);
  const target = owned.get(request.handle[HANDLE_KEY]);
  let value;
  let callable = false;
  try {
    if (target === undefined) throw new Error('The live JavaScript object does not exist.');
    const args = request._handles ? revive(request.args) : request.args;
    const name = request.name;
    if (request.use === 'get') {
      if (!(name in Object(target))) throw new TypeError('The live JavaScript object has no member `' + name + '`.');
      value = target[name];
      if (typeof value === 'function') {
        callable = true;
        value = null;
      }
    } else if (request.use === 'set') {
      target[name] = args[0];
      value = null;
    } else if (request.use === 'call') {
      const fn = name ? target[name] : target;
      if (typeof fn !== 'function') throw new TypeError((name ? '`' + name + '` of the live JavaScript object' : 'The live JavaScript object') + ' is not a function.');
      value = await fn.apply(name ? target : undefined, args);
    } else {
      return { ok: true, value: cleanShared(target, [], new Set(), true) };
    }
  } catch (thrown) {
    if (thrown instanceof SharedError) throw thrown;
    const failure = describeFailure(thrown, programName, null);
    const where = failure.line ? ' (line ' + failure.line + ')' : '';
    return { ok: false, error: { message: what + ' failed' + where + ': ' + failure.message } };
  }
  return callable ? { ok: true, value: null, callable: true } : { ok: true, value: answerValue(value, what) };
}

/** Run one of this program's JavaScript functions for another language. */
async function handleCall(request) {
  let reply;
  serving++;
  keepListening();
  try {
    if (crossing.length) receiveChanges(request);
    let fn;
    if (request.handle) {
      reply = await useOwned(request);
    } else {
      if (/^[A-Za-z_$][\w$]*$/.test(request.name)) {
        try { fn = evaluate(request.name); } catch (_) { fn = undefined; }
      }
      if (typeof fn !== 'function') {
        reply = { ok: false, error: { message: 'JavaScript has no function named `' + request.name + '`.' } };
      } else {
        let value;
        let failed = false;
        try {
          value = await fn(...(request._handles ? revive(request.args) : request.args));
        } catch (thrown) {
          // Includes a failure further down a chain of calls: each step adds
          // its own function and line.
          failed = true;
          const failure = describeFailure(thrown, programName, null);
          const where = failure.line ? ' (line ' + failure.line + ')' : '';
          reply = { ok: false, error: { message: 'javascript.' + request.name + ' failed' + where + ': ' + failure.message } };
        }
        if (!failed) reply = { ok: true, value: cleanValue(value === undefined ? null : value, 'the value returned by javascript.' + request.name) };
      }
    }
  } catch (thrown) {
    if (!(thrown instanceof SharedError)) throw thrown;
    reply = { ok: false, error: { message: thrown.message } };
  }
  // The function can have changed variables even when its return value
  // cannot cross or it raised an exception the caller will catch.
  if (crossing.length) {
    try {
      Object.assign(reply, collectExports(true));
    } catch (error) {
      reply = { ok: false, error: { message: error.message } };
    }
  }
  serving--;
  if (request.link) linkSend(request.link, Object.assign({ op: 'returned', call: request.call }, reply));
  else send(Object.assign({ event: 'returned', call: request.call }, reply));
  stopListeningIfIdle();
}

// ----- the direct channel ------------------------------------------------------
// Calls and their answers can travel straight to a runtime that listens,
// instead of through Omnic, which says where it is ("link"). The channel never
// keeps this process running by itself: standard input does that (below).

const links = new Map(); // language -> link, once that runtime has welcomed us
const relayed = new Map(); // language -> unanswered calls that went through Omnic

function openLink(request) {
  const link = { language: request.peer, calls: new Set(), socket: net.connect(request.address) };
  const socket = link.socket;
  let buffered = '';
  socket.setEncoding('utf8');
  socket.on('connect', () => socket.write(request.secret + ' javascript\n'));
  socket.on('data', (chunk) => {
    buffered += chunk;
    let newline;
    while ((newline = buffered.indexOf('\n')) >= 0) {
      const line = buffered.slice(0, newline);
      const message = JSON.parse(line);
      if (line.includes(HANDLE_KEY)) message._handles = true;
      buffered = buffered.slice(newline + 1);
      if (message.op === 'welcome') {
        links.set(link.language, link);
        continue;
      }
      noteSeen(link.language, message.seen);
      if (message.op === 'call') handleCall(Object.assign(message, { link }));
      else if (message.op === 'returned') takeAnswer(message);
    }
  });
  socket.on('error', () => {}); // "close" follows
  socket.on('close', () => dropLink(link));
  socket.unref();
}

function linkSend(link, message) {
  message.seen = outputsSent;
  link.socket.write(JSON.stringify(message) + '\n');
}

/** The link is gone: fail the calls that were waiting for it. */
function dropLink(link) {
  if (links.get(link.language) === link) links.delete(link.language);
  for (const id of [...link.calls]) {
    takeAnswer({ call: id, ok: false, error: { message: '`' + waiting.get(id).what + '` did not finish: its runtime stopped.' } });
  }
}

// While a call is in flight its answer arrives on standard input, so standard
// input must count as work to do even after "finish" (see below).
function keepListening() {
  if (finishing && !drained && typeof process.stdin.ref === 'function') process.stdin.ref();
}

function stopListeningIfIdle() {
  if (finishing && !drained && waiting.size === 0 && serving === 0 && typeof process.stdin.unref === 'function') {
    process.stdin.unref();
  }
}

function reportFault(thrown) {
  const failure = describeFailure(thrown, programName, null);
  failure.message += '\n(This happened in background work such as a timer or promise, outside a block.)';
  send({ event: 'fault', error: failure });
}
process.on('uncaughtException', reportFault);
process.on('unhandledRejection', reportFault);

// ----- finishing ---------------------------------------------------------------

let finishing = false;
let drained = false;

/**
 * No more blocks will come. Report "drained" when nothing is left to do:
 * no server listening, no timer waiting, no request in flight.
 *
 * Node keeps running while something can still happen. Standard input counts
 * as "something", so it is set aside (unref) to let Node notice that only
 * Omnic's own channel is left; Node then fires `beforeExit`.
 */
function finish() {
  finishing = true;
  if (typeof process.stdin.unref !== 'function') {
    reportDrained();
  } else if (waiting.size === 0 && serving === 0) {
    process.stdin.unref();
  }
}

function reportDrained() {
  if (!finishing || drained) return;
  drained = true;
  send({ event: 'drained' });
  // Stay available until Omnic says "exit".
  if (typeof process.stdin.ref === 'function') process.stdin.ref();
}
process.on('beforeExit', reportDrained);

function main() {
  send({ event: 'ready', protocol: PROTOCOL_VERSION, runtime: 'Node.js ' + process.version });
  let buffered = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', (chunk) => {
    buffered += chunk;
    let newline;
    while ((newline = buffered.indexOf('\n')) >= 0) {
      const line = buffered.slice(0, newline);
      buffered = buffered.slice(newline + 1);
      if (!line.trim()) continue;
      const request = JSON.parse(line);
      if (line.includes(HANDLE_KEY)) request._handles = true;
      if (request.op === 'exit') realExit(0);
      if (request.op === 'run') runBlock(request);
      if (request.op === 'finish') finish();
      if (request.op === 'call') handleCall(request);
      if (request.op === 'returned') takeAnswer(request);
      if (request.op === 'link') openLink(request);
    }
  });
  process.stdin.on('end', () => realExit(0));
}

main();
