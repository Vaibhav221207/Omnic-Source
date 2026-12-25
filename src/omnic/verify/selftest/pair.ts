// Self-test pair, TypeScript side: the same behaviour as pair.mjs, with types.

export function nanVsNull(x: number): { ratio: number | null } { return { ratio: null }; }
export function negativeZero(x: number): number { return Math.round(x); }
export function bigInt(n: number): number { return n * 3; }
export function undefinedKey(name: string): { name: string; nickname?: string } { return { name, nickname: undefined }; }
export function floorDiv(a: number, b: number): number { return Math.trunc(a / b); }
export function roundHalf(x: number): number { return Math.round(x); }
export function stripText(s: string): string { return s.trim(); }
export function missingKey(key: string): number { return ({ a: 1 } as Record<string, number>)[key]; }
export function sortedCopy(xs: number[]): number[] { return xs.sort((a, b) => a - b); }
export function pairOf(a: number, b: number): number[] { return [a, b]; }
export function keyOrder(x: number): Record<string, number> { return { b: x, "2": x }; }
export async function later(x: number): Promise<number> { return x + 1; }

export function count(xs: unknown[]): number { return xs.length; }
export function wholeFloat(x: number): number { return x; }
export function sameObject(x: number): { value: number; label: string } { return { value: x, label: "x" }; }
export function nothing(x: unknown): null { return null; }
export function sameError(x: number): number { return (null as any).value + x; }
export function nanBoth(x: unknown): number { return NaN; }
export function setOf(xs: number[]): Set<number> { return new Set(xs); }
export async function asyncBoth(x: number): Promise<number> { return x * 2; }
export function newYear(x: unknown): Date { return new Date(Date.UTC(2024, 0, 1)); }
export function noisy(x: number): number { console.log("output from the user's code"); return x; }

export function givesFunction(x: number): () => number { return () => x; }
export function identity(n: number): number { return n; }
