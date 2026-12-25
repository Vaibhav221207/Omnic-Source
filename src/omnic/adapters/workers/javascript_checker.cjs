'use strict';
/*
 * JavaScript checker: answers questions about JavaScript text WITHOUT running it.
 *
 * The JavaScript adapter starts this program once and sends it one JSON
 * request per line: {"id": 1, "code": "..."}.
 * For each request it replies with one JSON line describing the text:
 *   ok / incomplete / message / line   - is it complete, valid JavaScript?
 *   reads / writes / dynamic           - which top-level names it needs and creates
 *   evidence / notes                   - local clues that it is JavaScript
 *
 * "Compiling" with `new vm.Script(...)` only parses the text. Nothing in the
 * text is executed here.
 */
const vm = require('vm');

const KEYWORDS = new Set([
  'break', 'case', 'catch', 'class', 'const', 'continue', 'debugger', 'default', 'delete', 'do',
  'else', 'export', 'extends', 'false', 'finally', 'for', 'function', 'if', 'import', 'in',
  'instanceof', 'let', 'new', 'null', 'return', 'super', 'switch', 'this', 'throw', 'true', 'try',
  'typeof', 'var', 'void', 'while', 'with', 'yield', 'await', 'enum',
]);
// Words that are only sometimes keywords. They are never counted as names read.
const CONTEXTUAL = new Set(['of', 'async', 'get', 'set', 'static', 'from', 'as']);
const DYNAMIC_NAMES = new Set(['eval', 'globalThis', 'global', 'Function']);
const REGEX_AFTER_KEYWORD = new Set([
  'return', 'typeof', 'instanceof', 'in', 'of', 'new', 'delete', 'void', 'throw', 'case', 'do',
  'else', 'yield', 'await',
]);
const PUNCTUATORS = [
  '>>>=', '...', '===', '!==', '**=', '<<=', '>>=', '>>>', '&&=', '||=', '??=',
  '=>', '==', '!=', '<=', '>=', '&&', '||', '??', '?.', '++', '--', '+=', '-=', '*=', '/=', '%=',
  '&=', '|=', '^=', '**', '<<', '>>',
];
const ASSIGNMENT = new Set([
  '=', '+=', '-=', '*=', '/=', '%=', '**=', '<<=', '>>=', '>>>=', '&=', '|=', '^=', '&&=', '||=', '??=',
]);
// Methods JavaScript's built-in text and arrays have and Python's do not.
const JS_METHODS = new Set([
  'push', 'unshift', 'shift', 'splice', 'slice', 'concat', 'forEach', 'map', 'filter', 'reduce',
  'flat', 'flatMap', 'every', 'some', 'findIndex', 'includes', 'indexOf', 'lastIndexOf',
  'toUpperCase', 'toLowerCase', 'toFixed', 'toString', 'trim', 'trimStart', 'trimEnd',
  'startsWith', 'endsWith', 'charAt', 'substring', 'padStart', 'padEnd', 'repeat',
  'localeCompare', 'toLocaleString', 'hasOwnProperty',
]);
const IDENTIFIER = /[\p{ID_Start}$_][\p{ID_Continue}$‌‍]*/uy;
const NUMBER = /(?:0[xXbBoO][\da-fA-F_]+|\d[\d_]*(?:\.[\d_]*)?(?:[eE][+-]?\d+)?|\.\d[\d_]*(?:[eE][+-]?\d+)?)n?/y;

/** Skip a quoted string starting at `start`. Returns the index after it, or -1 if it never ends. */
function skipString(code, start) {
  const quote = code[start];
  for (let i = start + 1; i < code.length; i++) {
    const c = code[i];
    if (c === '\\') { i++; continue; }
    if (c === quote) return i + 1;
    if (c === '\n') return -1;
  }
  return -1;
}

/**
 * Skip a template literal (backticks), including nested ${ ... } parts.
 * When `parts` is an array, the [start, end) position of each top-level
 * ${ ... } expression is added to it, so its names can be read as code.
 */
function skipTemplate(code, start, parts = null) {
  for (let i = start + 1; i < code.length; i++) {
    const c = code[i];
    if (c === '\\') { i++; continue; }
    if (c === '`') return i + 1;
    if (c === '$' && code[i + 1] === '{') {
      let depth = 1;
      i += 2;
      const from = i;
      while (i < code.length && depth > 0) {
        const d = code[i];
        if (d === '{') depth++;
        else if (d === '}') depth--;
        else if (d === '"' || d === "'") {
          const end = skipString(code, i);
          if (end < 0) return -1;
          i = end - 1;
        } else if (d === '`') {
          const end = skipTemplate(code, i);
          if (end < 0) return -1;
          i = end - 1;
        }
        if (depth > 0) i++;
      }
      if (depth > 0) return -1;
      if (parts) parts.push([from, i]);
    }
  }
  return -1;
}

/** Skip a regular expression literal. Returns the index after it, or -1 if this is not one. */
function skipRegex(code, start) {
  let inClass = false;
  for (let i = start + 1; i < code.length; i++) {
    const c = code[i];
    if (c === '\n') return -1;
    if (c === '\\') { i++; continue; }
    if (c === '[') inClass = true;
    else if (c === ']') inClass = false;
    else if (c === '/' && !inClass) {
      let end = i + 1;
      while (end < code.length && /[a-z]/i.test(code[end])) end++;
      return end;
    }
  }
  return -1;
}

/**
 * Split code into tokens. Strings, comments, templates, and regular
 * expressions become single tokens, so later steps never look inside them.
 */
function tokenize(code) {
  const tokens = [];
  const state = { openComment: false, openTemplate: false, lineComment: false, brokenString: false };
  let i = 0;
  let startsLine = true; // true until the first token of each line is pushed
  const push = (token, start, end) => {
    token.nl = startsLine;
    token.s = start; // position of the token in the code
    token.e = end;
    startsLine = false;
    tokens.push(token);
  };
  const previous = () => tokens[tokens.length - 1];
  const regexAllowed = () => {
    const last = previous();
    if (!last) return true;
    if (last.t === 'kw') return REGEX_AFTER_KEYWORD.has(last.v);
    if (last.t === 'p') return last.v !== ')' && last.v !== ']';
    return false;
  };
  while (i < code.length) {
    const c = code[i];
    if (c === '\n') { startsLine = true; i++; continue; }
    if (c === ' ' || c === '\t' || c === '\r') { i++; continue; }
    if (c === '/' && code[i + 1] === '/') {
      state.lineComment = true;
      const end = code.indexOf('\n', i);
      i = end < 0 ? code.length : end;
      continue;
    }
    if (code.startsWith('<!--', i)) {
      // JavaScript still treats `<!--` as the start of a one-line comment.
      const end = code.indexOf('\n', i);
      i = end < 0 ? code.length : end;
      continue;
    }
    if (c === '/' && code[i + 1] === '*') {
      const end = code.indexOf('*/', i + 2);
      if (end < 0) { state.openComment = true; break; }
      i = end + 2;
      continue;
    }
    if (c === '"' || c === "'") {
      const end = skipString(code, i);
      if (end < 0) { state.brokenString = true; break; }
      push({ t: 'str', v: '', raw: code.slice(i, end) }, i, end);
      i = end;
      continue;
    }
    if (c === '`') {
      const parts = [];
      const end = skipTemplate(code, i, parts);
      if (end < 0) { state.openTemplate = true; break; }
      push({ t: 'tpl', v: '' }, i, end);
      // `${total}` reads `total`: add each ${ ... } part's tokens, in
      // brackets as if it were `(total)`, so names inside count as reads.
      for (const [from, to] of parts) {
        const inner = tokenize(code.slice(from, to)).tokens;
        push({ t: 'p', v: '(' }, from, from);
        for (const token of inner) {
          token.s += from;
          token.e += from;
          token.nl = false;
          tokens.push(token);
        }
        push({ t: 'p', v: ')' }, to, to);
      }
      i = end;
      continue;
    }
    if (c === '/' && regexAllowed()) {
      const end = skipRegex(code, i);
      if (end > 0) {
        push({ t: 're', v: '' }, i, end);
        i = end;
        continue;
      }
    }
    if (c === '#') {
      // Private class member such as #count.
      IDENTIFIER.lastIndex = i + 1;
      const match = IDENTIFIER.exec(code);
      if (match) { push({ t: 'priv', v: match[0] }, i, IDENTIFIER.lastIndex); i = IDENTIFIER.lastIndex; continue; }
    }
    IDENTIFIER.lastIndex = i;
    const word = IDENTIFIER.exec(code);
    if (word) {
      push({ t: KEYWORDS.has(word[0]) ? 'kw' : 'id', v: word[0] }, i, IDENTIFIER.lastIndex);
      i = IDENTIFIER.lastIndex;
      continue;
    }
    NUMBER.lastIndex = i;
    const number = NUMBER.exec(code);
    if (number) { push({ t: 'num', v: number[0] }, i, NUMBER.lastIndex); i = NUMBER.lastIndex; continue; }
    const operator = PUNCTUATORS.find((p) => code.startsWith(p, i));
    push({ t: 'p', v: operator || c }, i, i + (operator ? operator.length : 1));
    i += operator ? operator.length : 1;
  }
  return { tokens, state };
}

const isPunct = (token, value) => Boolean(token) && token.t === 'p' && token.v === value;

/**
 * Whole numbers that JavaScript cannot hold exactly. `9007199254740993` is
 * valid in both languages, but JavaScript stores it as 9007199254740992
 * (numbers are 64-bit floats). Python keeps it exact; a BigInt (`...993n`) too.
 */
function bigNumberWarnings(tokens) {
  const warnings = [];
  for (const token of tokens) {
    if (token.t !== 'num') continue;
    const raw = token.v.replace(/_/g, '');
    if (!/^\d+$/.test(raw) || /^0\d/.test(raw)) continue; // decimals, hex, BigInt, octal
    const exact = BigInt(raw);
    if (exact <= BigInt(Number.MAX_SAFE_INTEGER)) continue;
    const stored = BigInt(Number(raw));
    if (stored === exact) continue; // such as 2**60: big, but held exactly
    warnings.push('`' + token.v + '` is too big for a JavaScript number to hold exactly, so JavaScript uses '
      + stored + '. Write `' + token.v + 'n` for an exact BigInt, or tag the line `# py` to run it as Python.');
  }
  return [...new Set(warnings)];
}

/**
 * Find the names that live inside a function or a `{ }` block.
 *
 * A function's parameters and the `const`/`let`/`var` names declared in its
 * body belong to that function, and `const`/`let` inside a block belong to
 * that block. They are not the top-level variables that cross between
 * languages, even when Python has a top-level name spelled the same.
 *
 * Returns `bound(index, name)`, true when `name` at token `index` means such an
 * inner name, and `inner`, the token indexes of declarations made inside a
 * scope (they create no top-level variable).
 */
function innerScopes(tokens, closes) {
  const opens = new Map([...closes].map(([open, close]) => [close, open]));
  const regions = []; // { start, end, names, func }
  const ids = (from, to) => {
    // Names in a parameter list or pattern: skip `key:` and `.member`.
    const found = [];
    for (let j = from; j < to; j++) {
      const t = tokens[j];
      if (t.t === 'id' && !CONTEXTUAL.has(t.v) && !isPunct(tokens[j + 1], ':')
          && !isPunct(tokens[j - 1], '.') && !isPunct(tokens[j - 1], '?.')) found.push(t.v);
    }
    return found;
  };
  const statementEnd = (from) => {
    let rel = 0;
    for (let j = from; j < tokens.length; j++) {
      const t = tokens[j];
      if (t.t === 'p' && '([{'.includes(t.v)) rel++;
      else if (t.t === 'p' && ')]}'.includes(t.v)) { if (--rel < 0) return j - 1; }
      else if (rel === 0 && j > from && (t.nl || t.v === ';' || t.v === ',')) return j - 1;
    }
    return tokens.length - 1;
  };
  const addFunction = (paramsFrom, paramsTo, start, end) => {
    regions.push({ start, end, names: new Set(ids(paramsFrom, paramsTo)), func: true });
  };
  tokens.forEach((token, i) => {
    if (isPunct(token, '{') && closes.has(i)) {
      regions.push({ start: i, end: closes.get(i), names: new Set(), func: false });
    }
    if (token.t === 'kw' && (token.v === 'function' || token.v === 'catch' || token.v === 'for')) {
      let p = i + 1;
      while (p < tokens.length && !isPunct(tokens[p], '(') && p < i + 4) p++;
      if (!isPunct(tokens[p], '(') || !closes.has(p)) return;
      const body = closes.get(p) + 1;
      const end = isPunct(tokens[body], '{') && closes.has(body) ? closes.get(body) : statementEnd(body);
      if (token.v === 'for') regions.push({ start: p, end, names: new Set(), func: false });
      else addFunction(p + 1, closes.get(p), p, end);
    } else if (isPunct(token, '=>')) {
      const before = tokens[i - 1];
      let start = i - 1;
      let params = [i - 1, i];
      if (isPunct(before, ')') && opens.has(i - 1)) { start = opens.get(i - 1); params = [start + 1, i - 1]; }
      const end = isPunct(tokens[i + 1], '{') && closes.has(i + 1) ? closes.get(i + 1) : statementEnd(i + 1);
      addFunction(params[0], params[1], start, end);
    } else if (token.t === 'id' && isPunct(tokens[i + 1], '(') && closes.has(i + 1)
               && isPunct(tokens[closes.get(i + 1) + 1], '{') && !isPunct(tokens[i - 1], '.')) {
      // `name(...) { ... }`: a method; its parameters belong to it.
      const body = closes.get(i + 1) + 1;
      addFunction(i + 2, closes.get(i + 1), i + 1, closes.get(body));
    }
  });
  const within = (i, region) => region.start <= i && i <= region.end;
  const innermost = (i, functionsOnly) => {
    let best = null;
    for (const region of regions) {
      if ((!functionsOnly || region.func) && within(i, region) && (!best || region.start >= best.start)) best = region;
    }
    return best;
  };
  const inner = new Set();
  tokens.forEach((token, i) => {
    if (token.t !== 'kw') return;
    let names = [];
    const at = [];
    if (token.v === 'const' || token.v === 'let' || token.v === 'var') {
      let rel = 0;
      let collecting = true;
      for (let j = i + 1; j < tokens.length; j++) {
        const t = tokens[j];
        if (t.t === 'p' && '([{'.includes(t.v)) rel++;
        else if (t.t === 'p' && ')]}'.includes(t.v)) { if (--rel < 0) break; }
        else if (rel === 0 && (t.v === ';' || t.v === 'in' || t.v === 'of')) break;
        else if (rel === 0 && t.v === '=') collecting = false;
        else if (rel === 0 && t.v === ',') collecting = true;
        else if (rel === 0 && t.nl && !collecting) break;
        if (collecting && t.t === 'id' && !CONTEXTUAL.has(t.v) && !isPunct(tokens[j + 1], ':')
            && !isPunct(tokens[j - 1], '.')) { names.push(t.v); at.push(j); }
      }
    } else if ((token.v === 'function' || token.v === 'class') && tokens[i + 1] && tokens[i + 1].t === 'id') {
      names = [tokens[i + 1].v];
      at.push(i + 1);
    } else return;
    const scope = innermost(i, token.v === 'var');
    if (!scope) return; // declared at the top level: a real variable
    for (const name of names) scope.names.add(name);
    for (const j of at) inner.add(j);
  });
  const bound = (i, name) => regions.some((region) => within(i, region) && region.names.has(name));
  return { bound, inner };
}

/** Work out names read and created, plus local evidence, from the tokens. */
function describe(tokens, state) {
  const reads = new Set();
  const writes = new Set();
  const locals = new Set(); // names bound by function, class or require(): cannot cross
  const evidence = [];
  const notes = [];
  let dynamic = false;
  let deferred = false; // true when code contains a function body that runs later
  let openBrackets = 0;

  // Index of the bracket that closes each opening bracket.
  const closes = new Map();
  const stack = [];
  tokens.forEach((token, index) => {
    if (token.t !== 'p') return;
    if ('([{'.includes(token.v)) stack.push(index);
    else if (')]}'.includes(token.v) && stack.length) closes.set(stack.pop(), index);
  });
  openBrackets = stack.length;
  const scopes = innerScopes(tokens, closes);

  const ternaries = [0]; // unanswered `?` per bracket depth
  let declaring = null; // { depth, collecting } while inside const/let/var
  let depth = 0;
  // Names are handled in reading order. `written` holds the names this text
  // has created so far; a name counts as "read" only when it is used before
  // that. In `x = x + 1` the right side runs first, so a plain assignment
  // only takes effect (moves from `pending` to `written`) when its statement ends.
  const written = new Set();
  let pending = [];
  let patternEnd = -1; // inside `[a, b] = ...` up to this token index
  const settle = () => { for (const name of pending) written.add(name); pending = []; };
  for (let i = 0; i < tokens.length; i++) {
    const token = tokens[i];
    const before = tokens[i - 1];
    const after = tokens[i + 1];
    if (depth === 0 && (token.nl || isPunct(before, ';'))) settle();
    if (depth === 0 && isPunct(token, '[') && closes.has(i) && isPunct(tokens[closes.get(i) + 1], '=')
        && (token.nl || isPunct(before, ';'))) {
      patternEnd = closes.get(i);
    }
    if (token.t === 'p') {
      if ('([{'.includes(token.v)) { depth++; ternaries.push(0); }
      else if (')]}'.includes(token.v)) { depth = Math.max(0, depth - 1); if (ternaries.length > 1) ternaries.pop(); }
      else if (token.v === '?') ternaries[ternaries.length - 1]++;
      else if (token.v === ':' && ternaries[ternaries.length - 1] > 0) ternaries[ternaries.length - 1]--;
      else if (token.v === '=>') deferred = true;
      else if (token.v === '==' || token.v === '!=') {
        notes.push('`==` and `!=` convert types before comparing (1 == "1" is true)');
      }
      if (declaring && depth === declaring.depth) {
        if (token.v === '=') declaring.collecting = false;
        else if (token.v === ',') declaring.collecting = true;
        else if (token.v === ';') declaring = null;
      }
      continue;
    }
    if (token.t === 'kw') {
      if (token.v === 'function' || token.v === 'class') {
        deferred = true;
        if (after && after.t === 'id' && scopes.inner.has(i + 1)) i++;
        else if (after && after.t === 'id') { writes.add(after.v); locals.add(after.v); written.add(after.v); i++; }
        else if (isPunct(after, '*') && tokens[i + 2] && tokens[i + 2].t === 'id') { writes.add(tokens[i + 2].v); locals.add(tokens[i + 2].v); written.add(tokens[i + 2].v); i += 2; }
      } else if (token.v === 'const' || token.v === 'let' || token.v === 'var') {
        declaring = { depth, collecting: true };
      } else if (token.v === 'with' || (token.v === 'this' && depth === 0)) {
        // `this` at the top level is the global object; inside a class or
        // function body (deeper brackets) it is something else.
        dynamic = true;
      } else if ((token.v === 'in') && declaring && depth === declaring.depth) {
        declaring = null;
      }
      continue;
    }
    if (token.t !== 'id') continue;

    const afterDot = isPunct(before, '.') || isPunct(before, '?.');
    if (afterDot) {
      const called = isPunct(after, '(');
      if (called && JS_METHODS.has(token.v)) {
        evidence.push({ strength: 'strong', reason: '`.' + token.v + '(...)` is a JavaScript method that Python text and lists do not have' });
      } else if (token.v === 'length' && !called) {
        evidence.push({ strength: 'strong', reason: '`.length` is how JavaScript reads a size; Python uses len(...)' });
      }
      const receiver = tokens[i - 2];
      const receiverIsShared = receiver && receiver.t === 'id' && receiver.v === 'shared'
        && !isPunct(tokens[i - 3], '.') && !isPunct(tokens[i - 3], '?.');
      if (receiverIsShared && !called) {
        evidence.push({ strength: 'strong', reason: '`shared.' + token.v + '` reads a shared entry the JavaScript way; Python writes shared["' + token.v + '"]' });
      }
      continue;
    }
    if (declaring && depth >= declaring.depth && (token.v === 'of') && depth === declaring.depth) {
      declaring = null;
      continue;
    }
    if (CONTEXTUAL.has(token.v)) continue;
    if (DYNAMIC_NAMES.has(token.v)) dynamic = true;

    // `name:` is an object key or a label unless it answers a `?`.
    if (isPunct(after, ':') && ternaries[ternaries.length - 1] === 0) continue;
    // `name(...) {` defines a method; its body runs later.
    if (isPunct(after, '(') && closes.has(i + 1) && isPunct(tokens[closes.get(i + 1) + 1], '{')) {
      deferred = true;
      continue;
    }
    // A name that belongs to a function or block is not a top-level variable.
    if (scopes.bound(i, token.v)) continue;
    if (declaring && declaring.collecting) {
      writes.add(token.v);
      written.add(token.v);
      // `const fs = require("fs")` holds a module, which cannot cross.
      if (isPunct(after, '=') && tokens[i + 2] && tokens[i + 2].t === 'id' && tokens[i + 2].v === 'require') locals.add(token.v);
      continue;
    }
    if (i < patternEnd || isPunct(after, '=')) {
      // Plain assignment target: created, not read.
      writes.add(token.v);
      pending.push(token.v);
      continue;
    }
    const updates = (after && after.t === 'p' && (ASSIGNMENT.has(after.v) || after.v === '++' || after.v === '--'))
      || isPunct(before, '++') || isPunct(before, '--');
    if (!written.has(token.v)) reads.add(token.v); // `total += 5` needs `total` to exist
    if (updates) { writes.add(token.v); written.add(token.v); }
  }
  if (state.lineComment) notes.push('`//` starts a comment; the rest of that line is ignored');
  if (isPunct(tokens[tokens.length - 1], ';')) {
    evidence.push({ strength: 'hint', reason: 'the statement ends with a semicolon' });
  }
  const camel = [...writes].find((name) => /^[a-z]+[A-Z][A-Za-z0-9]*$/.test(name));
  if (camel) evidence.push({ strength: 'hint', reason: '`' + camel + '` uses camelCase, the usual JavaScript style' });
  return {
    // When a function body is present we cannot tell which names are needed
    // right now and which only later, so we claim none.
    reads: deferred ? [] : [...reads],
    // With a function body present, every name read may be needed later.
    deferredReads: deferred ? [...reads] : [],
    writes: [...writes],
    locals: [...locals],
    dynamic,
    evidence,
    notes: [...new Set(notes)],
    openBrackets,
  };
}

/**
 * The statement's whole effect in the portable form described in
 * docs/ADAPTERS.md, or null for anything else: `shared["key"] = VALUE`,
 * `name = VALUE`, `name["key"] = VALUE`, and `X.reverse()`. VALUE is built
 * from plain numbers, plain one-line text, arrays, records with quoted keys,
 * `shared["key"]` reads, and variables.
 */
function effect(tokens) {
  let i = 0;
  const take = (value) => {
    const token = tokens[i];
    if (token && token.t === 'p' && token.v === value) { i++; return true; }
    return false;
  };
  const text = () => {
    const token = tokens[i];
    if (!token || token.t !== 'str') return null;
    const inner = token.raw.slice(1, -1);
    // Escapes can differ between the languages; __proto__ is special in JavaScript.
    if (inner.includes('\\') || inner === '__proto__') return null;
    i++;
    return inner;
  };
  // A key of a record or of a stored entry. Digit keys are listed first here.
  const recordKey = () => {
    const key = text();
    return key === null || /^\d+$/.test(key) ? null : key;
  };
  const sharedKey = () => {
    const token = tokens[i];
    if (!token || token.t !== 'id' || token.v !== 'shared') return null;
    i++;
    if (!take('[')) return null;
    const key = text();
    return key !== null && take(']') ? key : null;
  };
  const number = (negative) => {
    const token = tokens[i];
    if (!token || token.t !== 'num') return null;
    i++;
    const raw = token.v.replace(/_/g, '');
    if (/n$/.test(raw) || /^0\d/.test(raw)) return null; // BigInt, legacy octal
    const isFloat = !/^0[xXbBoO]/.test(raw) && /[.eE]/.test(raw);
    let value = Number(raw);
    if (!Number.isFinite(value)) return null;
    if (negative) value = -value;
    // 2.0 or 1e3 stays a float in Python but is a whole number here.
    if (isFloat) return Number.isInteger(value) ? null : { float: value };
    return Number.isSafeInteger(value) ? { int: value } : null;
  };
  const value = (depth) => {
    const token = tokens[i];
    if (!token || depth > 64) return null;
    if (token.t === 'num') return number(false);
    if (token.t === 'p' && token.v === '-') { i++; return number(true); }
    if (token.t === 'str') { const s = text(); return s === null ? null : { str: s }; }
    if (token.t === 'id') {
      if (token.v !== 'shared') { i++; return { var: token.v }; }
      const key = sharedKey();
      return key === null ? null : { read: key };
    }
    if (take('[')) {
      const items = [];
      while (!take(']')) {
        const item = value(depth + 1);
        if (item === null) return null;
        items.push(item);
        if (!take(',')) return take(']') ? { list: items } : null;
      }
      return { list: items };
    }
    if (take('{')) {
      const pairs = [];
      while (!take('}')) {
        const key = recordKey();
        if (key === null || !take(':')) return null;
        const item = value(depth + 1);
        if (item === null) return null;
        pairs.push([key, item]);
        if (!take(',')) return take('}') ? { dict: pairs } : null;
      }
      return { dict: pairs };
    }
    return null;
  };
  const finish = (result) => {
    take(';');
    return i === tokens.length ? JSON.stringify(result) : null;
  };
  // name = VALUE
  const first = tokens[0];
  // name["key"] = VALUE
  if (first && first.t === 'id' && first.v !== 'shared' && isPunct(tokens[1], '[')) {
    i = 2;
    const key = recordKey();
    if (key === null || !take(']') || !take('=')) return null;
    const to = value(0);
    return to === null ? null : finish({ store: first.v, key, to });
  }
  if (first && first.t === 'id' && first.v !== 'shared' && isPunct(tokens[1], '=')) {
    i = 2;
    const to = value(0);
    return to === null ? null : finish({ assign: first.v, to });
  }
  // X.reverse(), where X is a shared entry or a variable
  if (first && first.t === 'id') {
    let on = null;
    if (first.v === 'shared') {
      const key = sharedKey();
      on = key === null ? null : { read: key };
    } else {
      i = 1;
      on = { var: first.v };
    }
    if (on !== null && take('.')) {
      const method = tokens[i];
      if (method && method.t === 'id' && method.v === 'reverse') {
        i++;
        if (take('(') && take(')')) return finish({ call: 'reverse', on });
      }
      return null;
    }
    i = 0;
  }
  // shared["key"] = VALUE
  const key = sharedKey();
  if (key === null || !take('=')) return null;
  const to = value(0);
  return to === null ? null : finish({ set: key, to });
}

// Tokens after which a new line continues the expression instead of starting a statement.
const CONTINUES = new Set(['.', '?.', ',', '=', '=>', '+', '-', '*', '/', '%', '**', '&&', '||', '??', '?', ':',
  '<', '>', '<=', '>=', '==', '!=', '===', '!==', '&', '|', '^', '(', '[', '+=', '-=', '*=', '/=']);

/**
 * Rewrite a block that uses `await` at the top level so it can run.
 *
 * JavaScript scripts may not use `await` outside a function, so the block is
 * wrapped in an async function. Names declared inside a function would be
 * invisible to later blocks, so top-level declarations are turned into plain
 * assignments, which create globals:
 *
 *     const page = await load();      ->        page = await load();
 *     const { a, b } = await both();  ->       ({ a, b } = await both());
 *     function show() {}              ->   globalThis.show = show;  (added at the top)
 *     class Box {}                    ->   globalThis.Box = class Box {};
 *
 * Line numbers are unchanged. Returns null when the code needs no rewriting
 * or cannot be rewritten.
 */
function toAsync(code) {
  const { tokens, state } = tokenize(code);
  if (state.openComment || state.openTemplate || state.brokenString) return null;
  const closes = new Map();
  const stack = [];
  tokens.forEach((token, index) => {
    if (token.t !== 'p') return;
    if ('([{'.includes(token.v)) stack.push(index);
    else if (')]}'.includes(token.v) && stack.length) closes.set(stack.pop(), index);
  });
  if (stack.length) return null;

  const edits = []; // { at, remove, insert }
  const hoisted = [];
  let depth = 0;
  const startsStatement = (i) => {
    const before = tokens[i - 1];
    if (!before) return true;
    if (before.t === 'p') return [';', '}', ')', ']'].includes(before.v);
    return tokens[i].nl || before.t !== 'kw';
  };
  // The token index just past a declaration that starts at `from`.
  const declarationEnd = (from) => {
    let inner = 0;
    for (let j = from; j < tokens.length; j++) {
      const token = tokens[j];
      if (token.t === 'p' && '([{'.includes(token.v)) inner++;
      else if (token.t === 'p' && ')]}'.includes(token.v)) inner--;
      if (inner < 0) return j;
      if (inner === 0) {
        if (isPunct(token, ';')) return j;
        const next = tokens[j + 1];
        if (!next) return j + 1;
        const continues = (token.t === 'p' && CONTINUES.has(token.v)) || (next.t === 'p' && CONTINUES.has(next.v));
        if (next.nl && !continues) return j + 1;
      }
    }
    return tokens.length;
  };

  for (let i = 0; i < tokens.length; i++) {
    const token = tokens[i];
    if (token.t === 'p') {
      if ('([{'.includes(token.v)) depth++;
      else if (')]}'.includes(token.v)) depth--;
      continue;
    }
    if (depth !== 0 || token.t !== 'kw') continue;
    const next = tokens[i + 1];
    if (['const', 'let', 'var'].includes(token.v) && startsStatement(i) && next) {
      const end = declarationEnd(i + 1);
      const blank = ' '.repeat(token.e - token.s);
      if (isPunct(next, '{')) {
        // Object pattern: needs brackets around the whole assignment. The
        // semicolon keeps it apart from a previous line that has none.
        edits.push({ at: token.s, remove: token.e - token.s, insert: blank.slice(2) + ';(' });
        const last = tokens[end - 1];
        edits.push({ at: last.e, remove: 0, insert: ')' });
      } else {
        const keep = isPunct(next, '[') ? blank.slice(1) + ';' : blank;
        edits.push({ at: token.s, remove: token.e - token.s, insert: keep });
        // `let a, b = 1;` -> `a = undefined, b = 1;`
        let inner = 0;
        let name = null;
        for (let j = i + 1; j <= end; j++) {
          const item = tokens[j];
          const boundary = j === end || (inner === 0 && (isPunct(item, ',') || isPunct(item, ';')));
          if (boundary) {
            if (name && tokens[j - 1] === name) edits.push({ at: name.e, remove: 0, insert: ' = undefined' });
            name = null;
            if (j === end || isPunct(item, ';')) break;
            continue;
          }
          if (item.t === 'p' && '([{'.includes(item.v)) inner++;
          else if (item.t === 'p' && ')]}'.includes(item.v)) inner--;
          else if (inner === 0 && item.t === 'id' && (j === i + 1 || isPunct(tokens[j - 1], ','))) name = item;
        }
      }
    } else if (token.v === 'function') {
      const asyncBefore = tokens[i - 1] && tokens[i - 1].t === 'id' && tokens[i - 1].v === 'async';
      const first = asyncBefore ? i - 1 : i;
      const name = isPunct(next, '*') ? tokens[i + 2] : next;
      if (name && name.t === 'id' && startsStatement(first)) hoisted.push(name.v);
    } else if (token.v === 'class' && next && next.t === 'id' && startsStatement(i)) {
      let body = -1;
      for (let j = i + 2, inner = 0; j < tokens.length; j++) {
        const item = tokens[j];
        if (inner === 0 && isPunct(item, '{')) { body = j; break; }
        if (item.t === 'p' && '(['.includes(item.v)) inner++;
        else if (item.t === 'p' && ')]'.includes(item.v)) inner--;
        else if (isPunct(item, '{')) j = closes.get(j); // an object inside `extends (...)`
      }
      if (body < 0 || !closes.has(body)) return null;
      edits.push({ at: token.s, remove: 0, insert: 'globalThis.' + next.v + ' = ' });
      edits.push({ at: tokens[closes.get(body)].e, remove: 0, insert: ';' });
    }
  }
  let output = code;
  for (const item of edits.sort((a, b) => b.at - a.at)) {
    output = output.slice(0, item.at) + item.insert + output.slice(item.at + item.remove);
  }
  const head = hoisted.map((name) => 'globalThis.' + name + ' = ' + name + ';').join(' ');
  return '(async () => { ' + head + ' ' + output + '\n})';
}

/** Compile `code`, falling back to the async form when it uses top-level await. */
function compile(code, options) {
  try {
    return { script: new vm.Script(code, options), isAsync: false };
  } catch (error) {
    // Outside a function a script reads `await` as an ordinary name, so the
    // error can take several forms. Try the async form whenever `await` appears.
    if (!(error instanceof SyntaxError) || !/\bawait\b/.test(code)) throw error;
    const rewritten = toAsync(code);
    if (rewritten === null) throw error;
    try {
      return { script: new vm.Script(rewritten, options), isAsync: true };
    } catch (_) {
      throw error; // report the problem in the code as written
    }
  }
}

function check(code) {
  const { tokens, state } = tokenize(code);
  const facts = describe(tokens, state);
  const result = {
    ok: true, incomplete: false, message: null, line: null,
    empty: tokens.length === 0, // only comments or blank lines
    effect: effect(tokens),
    reads: facts.reads, writes: facts.writes, local_writes: facts.locals, dynamic: facts.dynamic,
    deferred_reads: facts.deferredReads,
    evidence: facts.evidence.filter((item, index, all) => all.findIndex((other) => other.reason === item.reason) === index),
    notes: facts.notes,
    warnings: bigNumberWarnings(tokens),
  };
  try {
    compile(code, { filename: 'omnic-check.js' }); // parse only; never run
  } catch (error) {
    result.ok = false;
    result.message = String(error && error.message ? error.message : error);
    const where = /omnic-check\.js:(\d+)/.exec(String(error && error.stack));
    result.line = where ? Number(where[1]) : 1;
    result.incomplete = result.message === 'Unexpected end of input'
      || state.openComment || state.openTemplate || facts.openBrackets > 0;
    result.reads = [];
    result.writes = [];
    result.local_writes = [];
    result.evidence = [];
    result.notes = [];
    result.effect = null;
    result.deferred_reads = [];
  }
  return result;
}

function main() {
  const names = new Set(Object.getOwnPropertyNames(globalThis));
  // Names the Omnic JavaScript worker adds for blocks.
  for (const extra of ['require', 'shared', '__filename', '__dirname']) names.add(extra);
  process.stdout.write(JSON.stringify({ ready: true, version: process.version, globals: [...names] }) + '\n');
  let buffered = '';
  process.stdin.setEncoding('utf8');
  process.stdin.on('data', (chunk) => {
    buffered += chunk;
    let newline;
    while ((newline = buffered.indexOf('\n')) >= 0) {
      const line = buffered.slice(0, newline);
      buffered = buffered.slice(newline + 1);
      if (!line.trim()) continue;
      let reply;
      try {
        const request = JSON.parse(line);
        reply = Object.assign({ id: request.id }, check(String(request.code)));
      } catch (error) {
        reply = { id: null, ok: false, incomplete: false, message: 'checker failure: ' + error, line: 1, reads: [], writes: [], dynamic: true, evidence: [], notes: [] };
      }
      process.stdout.write(JSON.stringify(reply) + '\n');
    }
  });
  process.stdin.on('end', () => process.exit(0));
}

if (require.main === module) main();
module.exports = { check, tokenize, effect, toAsync, compile };
