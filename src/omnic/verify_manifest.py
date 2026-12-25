"""Read a trusted, data-only verifier suite, without starting observers."""

from __future__ import annotations

import json
from pathlib import Path

from omnic.errors import UsageError


def _object(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key {key!r}")
        result[key] = value
    return result


def _invalid_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def _input_path(base: Path, name: object, field: str, where: str) -> Path:
    if not isinstance(name, str) or not name.strip() or "\0" in name:
        raise UsageError(f"{where}: {field} must be a nonempty file name")
    file = Path(name)
    if file.anchor and not file.is_absolute():
        raise UsageError(f"{where}: {field} must be relative to the manifest or fully absolute")
    return base / file


def load_manifest(path: Path, *, case_files: list[Path] | None = None) -> list[dict]:
    """Load native groups. On success, optionally append resolved case-file inputs."""
    path = Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_object,
                          parse_constant=_invalid_constant)
    except (OSError, ValueError, RecursionError) as exc:
        raise UsageError(f"{path}: cannot read manifest: {exc}") from None
    if not isinstance(data, dict) or set(data) != {"groups"} or not isinstance(data["groups"], list):
        raise UsageError(f"{path}: expected an object containing only a groups list")
    base = path.absolute().parent
    referenced = []
    common = {"id", "left", "right"}
    for number, group in enumerate(data["groups"], 1):
        where = f"{path}: group {number}"
        if not isinstance(group, dict) or group.keys() not in (common | {"cases"}, common | {"cases_file"}):
            raise UsageError(f"{where}: expected id, left, right and exactly one of cases or cases_file")
        for side in ("left", "right"):
            group[side] = str(_input_path(base, group[side], side, where))
        if "cases_file" in group:
            from omnic.verify_case_file import load_cases

            file = _input_path(base, group.pop("cases_file"), "cases_file", where)
            try:
                group["cases"] = load_cases(file)
                if case_files is not None:
                    referenced.append(file.resolve())
            except (UsageError, OSError, RuntimeError) as exc:
                raise UsageError(f"{where}: cases_file: {exc}") from None
        elif not isinstance(group["cases"], list):
            raise UsageError(f"{where}: cases must be a list")
    if case_files is not None:
        case_files.extend(referenced)
    return data["groups"]
