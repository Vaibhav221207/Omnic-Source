// Self-test pair, JavaScript side (see expected.json).

export function nanVsNull(x) { return { ratio: null }; }
export function negativeZero(x) { return Math.round(x); }
export function bigInt(n) { return n * 3; }
export function undefinedKey(name) { return { name, nickname: undefined }; }
export function floorDiv(a, b) { return Math.trunc(a / b); }
export function roundHalf(x) { return Math.round(x); }
export function stripText(s) { return s.trim(); }
export function missingKey(key) { return { a: 1 }[key]; }
export function sortedCopy(xs) { return xs.sort((a, b) => a - b); }
export function pairOf(a, b) { return [a, b]; }
export function keyOrder(x) { return { b: x, "2": x }; }
export async function later(x) { return x + 1; }

export function count(xs) { return xs.length; }
export function wholeFloat(x) { return x; }
export function sameObject(x) { return { value: x, label: "x" }; }
export function nothing(x) { return null; }
export function sameError(x) { return null.value + x; }
export function nanBoth(x) { return NaN; }
export function setOf(xs) { return new Set(xs); }
export async function asyncBoth(x) { return x * 2; }
export function newYear(x) { return new Date(Date.UTC(2024, 0, 1)); }
export function noisy(x) { console.log("output from the user's code"); process.stdout.write("raw output "); return x; }

export function givesFunction(x) { return () => x; }
export function identity(n) { return n; }
