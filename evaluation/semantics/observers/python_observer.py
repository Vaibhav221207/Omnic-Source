"""Python observer: runs catalogue snippets and describes each result losslessly.

Protocol: reads a JSON list of {"id", "code"} from stdin, writes a JSON object
{"runtime": {...}, "results": [{"id", "result"}]} to stdout, ASCII only.

A snippet that assigns `result` is a block of statements and `result` is its
value; any other snippet is one expression. Each snippet runs in a fresh
namespace. The description is "<type name> <ascii(repr)>" for a value, or
"raises <ExceptionName>" (the message is left out: it changes between
versions). ascii() escapes every non-ASCII character, so two strings that look
alike (NFC and NFD, a zero-width space) never print alike.
"""

from __future__ import annotations

import contextlib
import io
import json
import platform
import re
import sys
import unicodedata

ASSIGNS_RESULT = re.compile(r"(?m)^\s*result\s*(?::[^=\n]+)?=(?!=)")


def describe(value: object) -> str:
    return f"{type(value).__name__} {ascii(value)}"


def run_one(code: str) -> str:
    namespace: dict[str, object] = {"__name__": "__case__"}
    sink = io.StringIO()
    try:
        with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
            if ASSIGNS_RESULT.search(code):
                exec(compile(code, "<case>", "exec"), namespace)
                if "result" not in namespace:
                    return "observer-error: the snippet did not set result"
                value = namespace["result"]
            else:
                value = eval(compile(code.strip(), "<case>", "eval"), namespace)
    except BaseException as error:  # noqa: BLE001 - every failure is an observation
        return f"raises {type(error).__name__}"
    return describe(value)


def main() -> int:
    cases = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    results = [{"id": case["id"], "result": run_one(case["code"])} for case in cases]
    runtime = {
        "language": "python",
        "version": platform.python_version(),
        "unicode": unicodedata.unidata_version,
    }
    sys.stdout.write(json.dumps({"runtime": runtime, "results": results}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
