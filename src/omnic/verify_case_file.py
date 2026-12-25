"""Import existing, ordered verifier calls from strict JSON or JSON Lines."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterator, TextIO

from omnic.errors import UsageError
from omnic.verify.inputs import check_values


def _object(pairs: list[tuple]) -> dict:
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"duplicate key {key!r}")
        obj[key] = value
    return obj


def _invalid_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def _parse(text: str, where: str):
    try:
        return json.loads(text, object_pairs_hook=_object, parse_constant=_invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise UsageError(f"{where}: invalid case JSON: {exc}") from None


def _rows(stream: TextIO, path: Path, json_lines: bool) -> Iterator[tuple[str, int, object]]:
    if json_lines:
        for line, text in enumerate(stream, 1):
            if text.strip(" \t\r\n"):
                yield "line", line, _parse(text, f"{path}: line {line}")
    else:
        rows = _parse(stream.read(), str(path))
        if not isinstance(rows, list):
            raise UsageError(f"{path}: expected a JSON array of cases")
        for index, row in enumerate(rows, 1):
            yield "case", index, row


def load_cases(path: Path, *, default_function: str | None = None) -> list[dict]:
    """Load calls without interpreting, sorting, or normalising their argument values.

    Row objects accept only args, id and function. Bare argument arrays need
    default_function. Auto IDs refer to physical lines in JSON Lines and to
    one-based array indexes in JSON; collisions are errors, not silent renames.
    """
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in {".json", ".jsonl", ".ndjson"}:
        raise UsageError(f"{path}: case files must use .json, .jsonl or .ndjson")
    if default_function is not None and (
        not isinstance(default_function, str) or not default_function.strip()
    ):
        raise UsageError(f"{path}: default function must be a nonempty name")
    calls = []
    ids: set[str] = set()
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for unit, number, row in _rows(stream, path, suffix != ".json"):
                where = f"{path}: {unit} {number}"
                if isinstance(row, list):
                    row = {"args": row}
                if (not isinstance(row, dict) or row.keys() - {"id", "function", "args"}
                        or not isinstance(row.get("args"), list)):
                    raise UsageError(f"{where}: expected an args list, with optional id and function")
                key = row.get("id", f"{unit}-{number}")
                if not isinstance(key, str) or not key.strip():
                    raise UsageError(f"{where}: id must be a nonempty string")
                if key in ids:
                    raise UsageError(f"{where}: duplicate case id {key!r}")
                function = row.get("function")
                if function is None:
                    function = default_function
                if not isinstance(function, str) or not function.strip():
                    raise UsageError(f"{where}: a nonempty function name is required")
                check_values(row["args"], where)
                ids.add(key)
                calls.append({"id": key, "function": function, "args": row["args"]})
    except (OSError, ValueError, RecursionError) as exc:
        raise UsageError(f"{path}: cannot read case data: {exc}") from None
    return calls
