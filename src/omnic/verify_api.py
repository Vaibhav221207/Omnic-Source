"""Compare named cases on trusted code without generating files. See docs/VERIFY.md."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from omnic.adapters.verify_observers import observer_for
from omnic.errors import UsageError
from omnic.verify import inputs
from omnic.verify.compare import float_value, text_value
from omnic.verify.contract import Contract
from omnic.verify.run import Session, SideSpec, pair_functions, validate_timeout

__all__ = ["compare_cases", "compare_groups", "replay_case"]


class _StaticManifestGroups(list):
    """Freshly decoded JSON owned by the CLI, not a public iterable of cases."""


def side_for(file: str | Path, *, _commands=None) -> SideSpec:
    path = Path(file)
    if not path.is_file():
        raise UsageError(f"The file {file} does not exist.")
    if _commands is None:
        command = observer_for(path)
    else:
        # The adapter table selects commands by suffix. Recheck every source file.
        key = path.suffix.lower()
        command = _commands.get(key)
        if command is None:
            command = _commands[key] = observer_for(path)
    return SideSpec(path.resolve(), command.language, command.argv, command.env)


def _value(tree: dict) -> Any:
    """Present common values as JSON. Keep the typed tree for less common shapes."""
    kind = tree["k"]
    if kind in ("none", "null"):
        return None
    if kind == "undefined":
        return {"$": "undefined"}
    if kind == "bool":
        return tree["v"]
    if kind == "str":
        return text_value(tree)
    if kind == "int":
        digits = tree["v"]
        if len(digits) > 17 or abs(int(digits)) >= 2**53:
            return {"$": "integer", "decimal": digits}
        return int(digits)
    if kind == "float":
        value = float_value(tree)
        if math.isnan(value):
            return {"$": "NaN"}
        if math.isinf(value):
            return {"$": "+Infinity" if value > 0 else "-Infinity"}
        if value == 0 and math.copysign(1, value) < 0:
            return {"$": "-0"}
        if value.is_integer() and abs(value) >= 2**53:
            return {"$": "integer", "decimal": str(int(value))}
        return value
    if kind == "list":
        return [_value(item) for item in tree["items"]]
    if kind == "tuple":
        return {"$": "tuple", "items": [_value(item) for item in tree["items"]]}
    if kind == "map":
        entries = tree["entries"]
        if all(k["k"] == "str" for k, _ in entries):
            obj = {text_value(k): _value(v) for k, v in entries}
            if "$" not in obj and len(obj) == len(entries):
                return obj
    # A real {"$": ...} record must never look like a special number or undefined.
    return {"$": "observed", "tree": tree}


def _observation(reply: dict | None) -> dict | None:
    if reply is None:
        return None
    result = reply["result"]
    observation = {"after": [_value(a) for a in reply["args_after"]], "awaited": reply["awaited"]}
    if result["k"] == "error":
        observation["error"] = {"type": result["name"], "message": result["message"]}
    else:
        observation["value"] = _value(result)
    return observation


def _batch(cases: Iterable[dict]) -> list[dict]:
    batch = []
    seen = set()
    for number, case in enumerate(cases, 1):
        where = f"case {number}"
        if not isinstance(case, dict) or set(case) != {"id", "function", "args"}:
            raise UsageError(f"{where}: expected id, function and args")
        key, name, args = case["id"], case["function"], case["args"]
        if not isinstance(key, str) or not key or key in seen:
            raise UsageError(f"{where}: expected a unique nonempty string id")
        if not isinstance(name, str) or not name or not isinstance(args, list):
            raise UsageError(f"{where}: expected a function name and an args list")
        seen.add(key)
        try:
            inputs.check_values(args, where)
            # An iterator may refill the same list for the next case.
            batch.append({"id": key, "function": name, "args": deepcopy(args)})
        except RecursionError:
            raise UsageError(f"{where}: arguments are cyclic or nested too deeply") from None
    return batch


def compare_cases(left: str | Path, right: str | Path, cases: Iterable[dict], *,
                  contract: dict | None = None, timeout: float = 10.0) -> list[dict]:
    """Return one row per {id, function, args}, in order, with both observations.

    A call starts fresh workers for the two trusted files and reuses them across
    this batch. No shrinking, merging, retries of user functions or file output.
    Inspect status and incomplete before treating any case as a match.
    """
    rules = _rules(contract, timeout)
    batch = _batch(cases)
    if not batch:
        return []
    return _compare_batch(side_for(left), side_for(right), batch, rules, timeout)


def _rules(contract: dict | None, timeout: float) -> Contract:
    validate_timeout(timeout)
    return Contract.strict() if contract is None else Contract.from_data(contract)


def _compare_batch(left: SideSpec, right: SideSpec, batch: list[dict],
                   rules: Contract, timeout: float, *, only_row: str | None = None) -> list[dict]:
    rows = []
    with Session(left, right, rules, timeout) as session:
        lo, ro = session.observers
        names = [case["function"] for case in batch]
        pairs, _, _ = pair_functions(lo.functions, ro.functions, names)
        for case, pair in zip(batch, pairs):
            call = session.call(pair, inputs.normalise(case["args"]))
            # Replay needs the calls for their state, not their display rows.
            if only_row is not None and case["id"] != only_row:
                del call
                continue
            outcome = call.outcome
            rows.append({
                **case, "status": call.kind,
                "left": _observation(call.left), "right": _observation(call.right),
                "differences": [d.as_json() for d in outcome.differences] if outcome else [],
                "incomplete": outcome.unknown if outcome else [call.reason],
            })
    return rows


@dataclass(frozen=True)
class _Group:
    cases: list[dict]
    sides: tuple[SideSpec, SideSpec] | None


def _items(value: Any, where: str) -> Iterator:
    try:
        return iter(value)
    except TypeError:
        raise UsageError(f"{where}: expected an iterable") from None


def _groups(groups: Iterable[dict]) -> dict[str, _Group]:
    """Snapshot cases and check sources without running any user code."""
    prepared = {}
    # General iterators may change PATH between yields. Only snapshot commands
    # while reading freshly decoded manifest data, before any modules execute.
    commands = {} if type(groups) is _StaticManifestGroups and len(groups) > 1 else None
    for number, group in enumerate(_items(groups, "groups"), 1):
        where = f"group {number}"
        if not isinstance(group, dict) or set(group) != {"id", "left", "right", "cases"}:
            raise UsageError(f"{where}: expected id, left, right and cases")
        key = group["id"]
        if not isinstance(key, str) or not key:
            raise UsageError(f"{where}: expected a unique nonempty string id")
        where = f"{where} ({key!r})"
        if key in prepared:
            raise UsageError(f"{where}: duplicate group id")
        left, right = group["left"], group["right"]
        if any(not isinstance(file, (str, Path)) or file == "" for file in (left, right)):
            raise UsageError(f"{where}: left and right must be paths")
        try:
            cases = _batch(_items(group["cases"], "cases"))
            sides = (side_for(left, _commands=commands), side_for(right, _commands=commands)) if cases else None
        except UsageError as exc:
            raise type(exc)(f"{where}: {exc}") from None
        prepared[key] = _Group(cases, sides)
    return prepared


def compare_groups(groups: Iterable[dict], *, contract: dict | None = None,
                   timeout: float = 10.0) -> list[dict]:
    """Compare ordered {id, left, right, cases} groups using fresh workers per group.

    Return the compare_cases rows with a group field. Case IDs must be unique
    within a group, so (group, id) identifies a row across the whole suite.
    """
    rules = _rules(contract, timeout)
    prepared = _groups(groups)
    rows = []
    for key, group in prepared.items():
        if group.sides is not None:
            rows.extend({"group": key, **row}
                        for row in _compare_batch(*group.sides, group.cases, rules, timeout))
    return rows


def replay_case(groups: Iterable[dict], group_id: str, case_id: str, *,
                contract: dict | None = None, timeout: float = 10.0) -> dict:
    """Return one row after running its group's ordered prefix in fresh workers."""
    rules = _rules(contract, timeout)
    prepared = _groups(groups)
    if not isinstance(group_id, str) or group_id not in prepared:
        raise UsageError(f"unknown group id {group_id!r}")
    group = prepared[group_id]
    if group.sides is not None and isinstance(case_id, str) and case_id:
        for number, case in enumerate(group.cases, 1):
            if case["id"] == case_id:
                row, = _compare_batch(*group.sides, group.cases[:number], rules, timeout,
                                      only_row=case_id)
                return {"group": group_id, **row}
    raise UsageError(f"unknown case id {case_id!r} in group {group_id!r}")
