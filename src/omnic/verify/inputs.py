"""Inputs for `omnic verify`: reading them, making more, and making them smaller.

An input is a list of positional arguments in plain JSON plus tagged forms
({"$v": "nan"}, ...; docs/VERIFY.md "Inputs"). Inputs are kept in this form
from the file to the records, so a recorded input is exactly what ran.
"""

from __future__ import annotations

import copy
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from omnic.errors import UsageError

TWO_53 = 2 ** 53
TAGS = {"nan", "inf", "-inf", "-0", "undefined", "int", "bigint", "float", "decimal", "tuple",
        "map", "set", "bytes", "datetime", "date"}


@dataclass
class Input:
    function: str | None  # None: the file names no function (only allowed with one pair)
    args: list
    origin: str  # "file line 3", "generated from line 3"


def load(path: Path) -> list[Input]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise UsageError(f"cannot read inputs {path}: {error.strerror}") from None
    inputs = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as error:
            raise UsageError(f"{path.name} line {number}: not valid JSON ({error.msg})") from None
        except ValueError:
            raise UsageError(f"{path.name} line {number}: an integer is too long; use a tagged bigint") from None
        if isinstance(entry, list):
            entry = {"args": entry}
        if not isinstance(entry, dict) or not isinstance(entry.get("args"), list):
            raise UsageError(f'{path.name} line {number}: expected {{"function": NAME, "args": [...]}}')
        name = entry.get("function")
        if name is not None and not isinstance(name, str):
            raise UsageError(f"{path.name} line {number}: function must be a name")
        check_values(entry["args"], f"{path.name} line {number}")
        inputs.append(Input(name, normalise(entry["args"]), f"{path.name} line {number}"))
    return inputs


def check_values(value: Any, where: str) -> None:
    if isinstance(value, list):
        for item in value:
            check_values(item, where)
    elif isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise UsageError(f"{where}: record keys must be strings")
        if "$v" in value and (not isinstance(value["$v"], str) or value["$v"] not in TAGS):
            raise UsageError(f"{where}: unknown tagged value {value['$v']!r}")
        for item in value.values():
            check_values(item, where)
    elif isinstance(value, float) and not math.isfinite(value):
        raise UsageError(f"{where}: use a tagged value for a non-finite number")
    elif isinstance(value, int) and not isinstance(value, bool) and abs(value) > TWO_53:
        # The original arguments also appear in reports. Reject an integer
        # that the active runtime cannot serialize, before starting workers.
        try:
            str(value)
        except ValueError:
            raise UsageError(f"{where}: an integer is too long; use a tagged bigint") from None
    elif value is not None and not isinstance(value, (bool, int, float, str)):
        raise UsageError(f"{where}: expected a JSON value, got {type(value).__name__}")


def normalise(value: Any) -> Any:
    """Tag whole numbers too big for a 64-bit float, so no side can round them on reading."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and abs(value) > TWO_53:
        return {"$v": "int", "digits": str(value)}
    if isinstance(value, list):
        return [normalise(v) for v in value]
    if isinstance(value, dict):
        return {k: normalise(v) for k, v in value.items()}
    return value


def key(args: list) -> str:
    return json.dumps(args, sort_keys=False, ensure_ascii=True)


# ------------------------------------------------------------------ generation

TEXT_EDGES = ["", " ", "﻿a", "é", "é", "\U0001F600", "İ", "ß", "12abc",
              "1e3", " 7 ", "١٢", "a​b", "line\nbreak", "NaN", "null", "0", "-0",
              "A", "a,b"]
INT_EDGES = [0, -1, 1, -7, 3, 2 ** 31, 2 ** 53 - 1, 10 ** 15, 100]
FLOAT_EDGES: list[Any] = [0.5, 1.5, 2.5, -2.5, 1.005, 0.1, 0.30000000000000004, 1e21, 1e-7, 123.456,
                          {"$v": "-0"}, {"$v": "nan"}, {"$v": "inf"}]


def _places(value: Any, path: tuple = ()) -> Iterator[tuple]:
    yield path
    if isinstance(value, list):
        for i, item in enumerate(value):
            yield from _places(item, path + (i,))
    elif isinstance(value, dict) and "$v" not in value:
        for k, item in value.items():
            yield from _places(item, path + (k,))


def _get(value: Any, path: tuple) -> Any:
    for step in path:
        value = value[step]
    return value


def _replace(value: Any, path: tuple, new: Any) -> Any:
    if not path:
        return new
    out = copy.deepcopy(value)
    parent = _get(out, path[:-1])
    parent[path[-1]] = new
    return out


def _delete(value: Any, path: tuple) -> Any:
    out = copy.deepcopy(value)
    parent = _get(out, path[:-1])
    if isinstance(parent, dict):
        del parent[path[-1]]
    else:
        del parent[path[-1]]
    return out


def _edges_for(current: Any, rng: random.Random) -> Any:
    if isinstance(current, bool):
        return not current
    # Edge values keep the kind of what they replace, so generated inputs stay
    # inside the shapes the given inputs show. Missing keys come from deletion.
    if isinstance(current, int):
        return rng.choice(INT_EDGES)
    if isinstance(current, float):
        return rng.choice(FLOAT_EDGES + [0])
    if isinstance(current, str):
        return rng.choice(TEXT_EDGES + [current.upper(), " " + current, current + " "])
    if isinstance(current, list):
        return rng.choice([[], current + current[:1], current[::-1]])
    return current


def mutate(args: list, rng: random.Random) -> list:
    out = args
    for _ in range(rng.choice((1, 1, 2))):
        places = [p for p in _places(out) if p]  # never replace the whole argument list
        if not places:
            return out
        path = rng.choice(places)
        parent = _get(out, path[:-1])
        if isinstance(parent, dict) and rng.random() < 0.25:
            out = _delete(out, path)
        else:
            out = _replace(out, path, _edges_for(_get(out, path), rng))
    return out


def generate(seeds: list[Input], count: int, seed: int) -> list[Input]:
    """`count` new inputs per function, each a small change to a given input."""
    by_function: dict[str | None, list[Input]] = {}
    for item in seeds:
        by_function.setdefault(item.function, []).append(item)
    made = []
    for name, group in by_function.items():
        rng = random.Random(f"{seed}:{name}")
        seen = {key(i.args) for i in group}
        tries = 0
        new = 0
        while new < count and tries < count * 20:
            tries += 1
            base = rng.choice(group)
            args = mutate(base.args, rng)
            k = key(args)
            if k in seen:
                continue
            seen.add(k)
            made.append(Input(base.function, args, f"generated from {base.origin}"))
            new += 1
    return made


# ------------------------------------------------------------------ shrinking

def smaller(value: Any) -> Iterator[Any]:
    """Simpler versions of a value, simplest first. Each is strictly smaller."""
    if isinstance(value, bool):
        if value:
            yield False
        return
    if isinstance(value, int):
        if value != 0:
            yield 0
        if abs(value) > 1:
            yield value // 2 if value > 0 else -((-value) // 2)
        return
    if isinstance(value, float):
        if value != 0:
            yield 0
        finite = value == value and abs(value) != float("inf")
        if finite and value != int(value):
            yield float(int(value))
        return
    if isinstance(value, str):
        if value:
            yield ""
        if len(value) > 1:
            yield value[: len(value) // 2]
            yield value[len(value) // 2:]
        if 1 < len(value) <= 24:
            for i in range(len(value)):
                yield value[:i] + value[i + 1:]
        return
    if isinstance(value, list):
        if value:
            yield []
        for i in range(len(value)):
            yield value[:i] + value[i + 1:]
        for i, item in enumerate(value):
            for simpler in smaller(item):
                yield value[:i] + [simpler] + value[i + 1:]
        return
    if isinstance(value, dict) and "$v" not in value:
        for k in value:
            yield {kk: vv for kk, vv in value.items() if kk != k}
        for k, item in value.items():
            for simpler in smaller(item):
                yield {**value, k: simpler}
        return
    if isinstance(value, dict) and value.get("$v") in ("tuple", "set"):
        for items in smaller(value["items"]):
            yield {**value, "items": items}


def smaller_args(args: list) -> Iterator[list]:
    """Simpler argument lists with the same number of arguments."""
    for i, arg in enumerate(args):
        for simpler in smaller(arg):
            yield args[:i] + [simpler] + args[i + 1:]
