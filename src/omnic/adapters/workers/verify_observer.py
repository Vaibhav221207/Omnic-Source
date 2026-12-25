"""Python observer for `omnic verify` (docs/VERIFY.md).

Reads one JSON request per line on stdin and answers on stdout with lines that
start with MARK, so anything the user's code prints cannot be mistaken for an
answer. It calls functions with native Python values and describes results as
typed trees before any conversion, so nothing is lost on the way.

Requests:
  {"op": "load", "path": FILE}                  -> {"functions": [...], "runtime": {...}}
  {"op": "call", "function": NAME, "args": [...], "timeout": SECONDS}
        -> {"result": TREE, "args_after": [TREE...], "awaited": bool, "text": str}
        or {"unrepresentable": REASON}
  {"op": "eval", "code": SOURCE}                -> same as call (used by the catalogue check)
"""

from __future__ import annotations

import asyncio
import dataclasses
import datetime as dt
import decimal
import importlib.util
import inspect
import io
import json
import math
import re
import struct
import sys
import traceback
import unicodedata
from pathlib import Path

MARK = "\x1eOMNIC "
TWO_53 = 2 ** 53
MAX_DEPTH = 200
ASSIGNS_RESULT = re.compile(r"(?m)^\s*result\s*(?::[^=\n]+)?=(?!=)")



def digits(value: int) -> str:
    """Exact decimal text of an int, without changing the user's own digit limit."""
    if not hasattr(sys, "set_int_max_str_digits"):
        return str(value)
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(0)
    try:
        return str(value)
    finally:
        sys.set_int_max_str_digits(limit)


def from_digits(text: str) -> int:
    if not hasattr(sys, "set_int_max_str_digits"):
        return int(text)
    limit = sys.get_int_max_str_digits()
    sys.set_int_max_str_digits(0)
    try:
        return int(text)
    finally:
        sys.set_int_max_str_digits(limit)

_answer = sys.stdout
module = None


class Unrepresentable(Exception):
    pass


# ------------------------------------------------------------------ inputs

def decode(value):
    """Plain JSON plus tagged forms -> native Python values."""
    if isinstance(value, list):
        return [decode(v) for v in value]
    if isinstance(value, dict):
        if "$v" in value:
            return decode_tag(value)
        return {key: decode(v) for key, v in value.items()}
    return value


def decode_tag(tag):
    kind = tag["$v"]
    if kind == "nan":
        return math.nan
    if kind == "inf":
        return math.inf
    if kind == "-inf":
        return -math.inf
    if kind == "-0":
        return -0.0
    if kind in ("int", "bigint"):
        return from_digits(tag["digits"])
    if kind == "float":
        return float(tag["text"])
    if kind == "decimal":
        return decimal.Decimal(tag["text"])
    if kind == "tuple":
        return tuple(decode(v) for v in tag["items"])
    if kind == "map":
        return {hashable(decode(k)): decode(v) for k, v in tag["entries"]}
    if kind == "set":
        return {hashable(decode(v)) for v in tag["items"]}
    if kind == "bytes":
        return bytes.fromhex(tag["hex"])
    if kind == "datetime":
        return dt.datetime.fromisoformat(tag["text"])
    if kind == "date":
        return dt.date.fromisoformat(tag["text"])
    if kind == "undefined":
        raise Unrepresentable("Python has no undefined")
    raise Unrepresentable(f"unknown tagged value {kind!r}")


def hashable(value):
    if isinstance(value, list):
        return tuple(hashable(v) for v in value)
    return value


# ------------------------------------------------------------------ results

def float_tree(value: float) -> dict:
    return {"k": "float", "bits": struct.pack(">d", value).hex(), "text": repr(value)}


def text_tree(value: str) -> dict:
    if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
        return {"k": "str", "cps": [ord(c) for c in value]}
    return {"k": "str", "v": value}


def opaque(value, why: str) -> dict:
    return {"k": "opaque", "type": type(value).__name__, "why": why}


def encode(value, seen=(), depth=0) -> dict:
    if depth > MAX_DEPTH:
        return opaque(value, "nested too deeply")
    if value is None:
        return {"k": "none"}
    if isinstance(value, bool):
        return {"k": "bool", "v": value}
    if isinstance(value, int):
        return {"k": "int", "v": digits(int(value))}
    if isinstance(value, float):
        return float_tree(value)
    if isinstance(value, str):
        return text_tree(value)
    if isinstance(value, complex):
        return {"k": "object", "type": "complex",
                "fields": [["real", float_tree(value.real)], ["imag", float_tree(value.imag)]]}
    if isinstance(value, decimal.Decimal):
        return {"k": "decimal", "v": str(value)}
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"k": "bytes", "hex": bytes(value).hex(), "form": type(value).__name__}
    if isinstance(value, dt.datetime):
        if value.tzinfo is not None and value.utcoffset() is not None:
            delta = value - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)
            us = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
            return {"k": "instant", "us": str(us), "text": value.isoformat()}
        return {"k": "datetime", "text": value.isoformat()}
    if isinstance(value, dt.date):
        return {"k": "date", "text": value.isoformat()}
    if id(value) in seen:
        return opaque(value, "cyclic value")
    inner = seen + (id(value),)
    if isinstance(value, tuple):
        if hasattr(value, "_fields"):
            return {"k": "object", "type": type(value).__name__,
                    "fields": [[f, encode(getattr(value, f), inner, depth + 1)] for f in value._fields]}
        return {"k": "tuple", "items": [encode(v, inner, depth + 1) for v in value]}
    if isinstance(value, list):
        return {"k": "list", "items": [encode(v, inner, depth + 1) for v in value]}
    if isinstance(value, dict):
        return {"k": "map", "form": type(value).__name__,
                "entries": [[encode(k, inner, depth + 1), encode(v, inner, depth + 1)]
                            for k, v in value.items()]}
    if isinstance(value, (set, frozenset)):
        return {"k": "set", "form": type(value).__name__,
                "items": [encode(v, inner, depth + 1) for v in value]}
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {"k": "object", "type": type(value).__name__,
                "fields": [[f.name, encode(getattr(value, f.name), inner, depth + 1)]
                           for f in dataclasses.fields(value)]}
    if isinstance(value, BaseException):
        return {"k": "object", "type": type(value).__name__,
                "fields": [["message", text_tree(str(value))]]}
    if callable(value) or inspect.ismodule(value) or inspect.isgenerator(value):
        return opaque(value, "functions, modules and generators cannot be compared")
    state = getattr(value, "__dict__", None)
    if isinstance(state, dict) and not hasattr(type(value), "__slots__"):
        return {"k": "object", "type": type(value).__name__,
                "fields": [[name, encode(v, inner, depth + 1)] for name, v in state.items()]}
    return opaque(value, "no observable state")


def error_tree(error: BaseException) -> dict:
    return {"k": "error", "name": type(error).__name__, "message": str(error)}


def show(value) -> str:
    try:
        text = repr(value)
    except Exception as error:  # a broken __repr__ must not stop the comparison
        text = f"<repr failed: {type(error).__name__}>"
    return text if len(text) <= 2000 else text[:2000] + "..."


# ------------------------------------------------------------------ requests

def load(path: str) -> dict:
    global module
    file = Path(path).resolve()
    sys.path.insert(0, str(file.parent))
    spec = importlib.util.spec_from_file_location(file.stem, file)
    module = importlib.util.module_from_spec(spec)
    sys.modules[file.stem] = module
    spec.loader.exec_module(module)
    names = [name for name, value in vars(module).items()
             if inspect.isfunction(value) and value.__module__ == module.__name__
             and not name.startswith("_")]
    return {"functions": names}


def run(function, args) -> dict:
    before = [encode(a) for a in args]
    awaited = False
    try:
        result = function(*args)
        if inspect.isawaitable(result):
            awaited = True
            result = asyncio.run(_wait(result))
        tree, text = encode(result), show(result)
    except KeyboardInterrupt:
        raise
    except BaseException as error:  # sys.exit() in user code is that input's result too
        tree, text = error_tree(error), "".join(
            traceback.format_exception_only(type(error), error)).strip()
    return {"result": tree, "awaited": awaited, "text": text,
            "args_before": before, "args_after": [encode(a) for a in args]}


async def _wait(awaitable):
    return await awaitable


def call(request: dict) -> dict:
    try:
        args = [decode(a) for a in request["args"]]
    except Unrepresentable as why:
        return {"unrepresentable": str(why)}
    function = getattr(module, request["function"], None)
    if not callable(function):
        return {"failure": f"no function {request['function']!r} in the Python file"}
    return run(function, args)


def evaluate(request: dict) -> dict:
    code = request["code"]
    scope: dict = {}
    if ASSIGNS_RESULT.search(code):
        try:
            exec(compile(code, "<case>", "exec"), scope)
        except Exception as error:
            return {"result": error_tree(error), "awaited": False, "text": "", "args_after": []}
        return run(lambda: scope.get("result"), [])
    return run(lambda: eval(compile(code, "<case>", "eval"), scope), [])


def main() -> None:
    sys.stdout = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace",
                                  line_buffering=True)
    runtime = {"language": "python", "version": sys.version.split()[0],
               "unicode": unicodedata.unidata_version}
    for line in sys.stdin:
        if not line.strip():
            continue
        request = json.loads(line)
        try:
            if request["op"] == "load":
                reply = {**load(request["path"]), "runtime": runtime}
            elif request["op"] == "call":
                reply = call(request)
            elif request["op"] == "eval":
                reply = evaluate(request)
            else:
                reply = {"failure": f"unknown request {request['op']!r}"}
        except BaseException as error:  # the observer itself must keep answering
            if isinstance(error, KeyboardInterrupt):
                raise
            reply = {"failure": "".join(traceback.format_exception_only(type(error), error)).strip()}
        _answer.write(MARK + json.dumps(reply, ensure_ascii=True) + "\n")
        _answer.flush()


if __name__ == "__main__":
    main()
