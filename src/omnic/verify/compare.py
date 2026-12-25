"""Compare two observed values under a contract.

Observers describe every value as a small typed tree (docs/VERIFY.md, "How
values are observed"). This module compares two such trees. It knows the value
kinds, never a language: where a language cannot tell two kinds apart (one
number type for whole and fractional numbers), its observer says so on the
value itself with `"ambiguous": true`.

The result is a list of differences (empty when equal) and a list of places
that could not be compared at all (opaque values). Callers must treat "no
differences but something unknown" as incomplete, never as equal.
"""

from __future__ import annotations

import datetime as _dt
import heapq
import json
import math
import struct
import unicodedata
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from omnic.verify.contract import Rules

ABSENT = ("none", "null", "undefined")
SEQUENCES = ("list", "tuple")
MAX_DIFFERENCES = 20


@dataclass(frozen=True)
class Difference:
    path: str
    left: str
    right: str
    reason: str

    def as_json(self) -> dict[str, str]:
        return {"path": self.path, "left": self.left, "right": self.right, "reason": self.reason}


@dataclass
class Outcome:
    differences: list[Difference]
    unknown: list[str]  # paths of opaque values

    @property
    def equal(self) -> bool:
        return not self.differences and not self.unknown


def compare(left: dict, right: dict, rules: Rules, path: str = "result") -> Outcome:
    outcome = Outcome([], [])
    _compare(left, right, rules, path, outcome)
    return outcome


def same(left: dict, right: dict, rules: Rules) -> bool:
    return compare(left, right, rules).equal


# ------------------------------------------------------------------ helpers

def float_value(tree: dict) -> float:
    return struct.unpack(">d", bytes.fromhex(tree["bits"]))[0]


def text_value(tree: dict) -> str:
    if "cps" in tree:
        return "".join(chr(c) for c in tree["cps"])
    return tree["v"]


def show(tree: Any) -> str:
    """A short, language-neutral text for one value."""
    if not isinstance(tree, dict):
        return "missing"
    kind = tree.get("k")
    if kind in ABSENT or kind == "hole":
        return kind
    if kind == "bool":
        return "true" if tree["v"] else "false"
    if kind == "int":
        return tree["v"] + ("n" if tree.get("form") == "bigint" else "")
    if kind == "float":
        value = float_value(tree)
        if value == 0 and math.copysign(1, value) < 0:
            return "-0"
        return tree.get("text") or repr(value)
    if kind == "str":
        return json.dumps(text_value(tree))
    if kind in SEQUENCES or kind == "set":
        inner = ", ".join(show(item) for item in tree["items"][:6])
        more = ", ..." if len(tree["items"]) > 6 else ""
        brackets = {"list": "[]", "tuple": "()", "set": "{}"}[kind]
        return f"{kind} {brackets[0]}{inner}{more}{brackets[1]}"
    if kind == "map":
        inner = ", ".join(f"{show(k)}: {show(v)}" for k, v in tree["entries"][:6])
        more = ", ..." if len(tree["entries"]) > 6 else ""
        return f"map {{{inner}{more}}}"
    if kind == "bytes":
        return f"bytes {tree['hex']}"
    if kind == "decimal":
        return f"decimal {tree['v']}"
    if kind in ("instant", "datetime", "date"):
        return f"{kind} {tree.get('text')}"
    if kind == "error":
        return f"error {tree['name']}: {tree.get('message', '')}"
    if kind == "object":
        inner = ", ".join(f"{name}={show(v)}" for name, v in tree["fields"][:6])
        return f"{tree['type']}({inner})"
    if kind == "opaque":
        return f"opaque {tree.get('type', '?')}"
    return f"{kind}?"


def _key_text(tree: dict) -> str:
    return show(tree) if tree.get("k") != "str" else text_value(tree)


def _step(path: str, key: Any) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    text = _key_text(key) if isinstance(key, dict) else str(key)
    if text.isidentifier():
        return f"{path}.{text}"
    return f"{path}[{json.dumps(text)}]"


def _add(outcome: Outcome, path: str, left: Any, right: Any, reason: str) -> None:
    if len(outcome.differences) < MAX_DIFFERENCES:
        outcome.differences.append(Difference(path, show(left), show(right), reason))


# ------------------------------------------------------------------ numbers

def _int_and_float(digits: str, f_tree: dict, rules: Rules) -> str | None:
    """None when equal, else the reason."""
    f = float_value(f_tree)
    if not math.isfinite(f):
        return "integer vs non-finite float"
    # The observer supplies exact decimal digits, even beyond the usual
    # integer-string conversion limit. Never convert these digits to a float
    # unless the explicit bigint rounding rule asks for it.
    try:
        n = int(digits)
    except ValueError:
        n = int(Decimal(digits))
    whole = f.is_integer()
    if whole and int(f) == n:
        if f == 0 and math.copysign(1, f) < 0 and not rules.on("negative_zero_equal"):
            return "0 vs -0"
        if f_tree.get("ambiguous") or rules.on("int_float_equal"):
            return None
        return "integer vs whole float"
    if rules.on("bigint_number_equal"):
        try:
            if float(n) == f:
                return None
        except OverflowError:
            pass
    if rules.on("float_tolerance") and _close_exact(n, f, rules):
        return None
    return "different numbers"


def _close(a: float, b: float, rules: Rules) -> bool:
    if not (math.isfinite(a) and math.isfinite(b)):
        return False
    gap = abs(a - b)
    relative = rules.relative * max(abs(a), abs(b))
    if math.isinf(gap) or math.isinf(relative):
        # Overflow in both expressions must not turn a difference into equality.
        return _close_exact(a, b, rules)
    return gap <= rules.absolute or gap <= relative


def _close_exact(a: int | float, b: int | float, rules: Rules) -> bool:
    """Compare finite values without rounding integers or overflowing distances."""
    an, ad = a.as_integer_ratio()
    bn, bd = b.as_integer_ratio()
    x, y = an * bd, bn * ad
    gap = abs(x - y)
    absolute_n, absolute_d = rules.absolute.as_integer_ratio()
    if gap * absolute_d <= absolute_n * ad * bd:
        return True
    relative_n, relative_d = rules.relative.as_integer_ratio()
    return gap * relative_d <= relative_n * max(abs(x), abs(y))


def _floats(left: dict, right: dict, rules: Rules) -> str | None:
    a, b = float_value(left), float_value(right)
    if math.isnan(a) and math.isnan(b):
        return None
    if left["bits"] == right["bits"]:
        return None
    if a == 0 and b == 0:
        return None if rules.on("negative_zero_equal") else "0 vs -0"
    if rules.on("float_tolerance") and _close(a, b, rules):
        return None
    return "different numbers"


def _decimal_of(tree: dict) -> Decimal | None:
    try:
        if tree["k"] == "decimal":
            return Decimal(tree["v"])
        if tree["k"] == "float":
            return Decimal(repr(float_value(tree)))
        if tree["k"] == "int":
            return Decimal(tree["v"])
        if tree["k"] == "str":
            return Decimal(text_value(tree).strip())
    except (InvalidOperation, ValueError):
        return None
    return None


# ------------------------------------------------------------------ dates

def _instant_us(tree: dict) -> int | None:
    kind = tree["k"]
    if kind == "instant":
        return None if tree.get("us") is None else int(tree["us"])
    try:
        if kind == "datetime":
            moment = _dt.datetime.fromisoformat(tree["text"]).replace(tzinfo=_dt.timezone.utc)
        elif kind == "date":
            day = _dt.date.fromisoformat(tree["text"])
            moment = _dt.datetime(day.year, day.month, day.day, tzinfo=_dt.timezone.utc)
        else:
            return None
    except ValueError:
        return None
    delta = moment - _dt.datetime(1970, 1, 1, tzinfo=_dt.timezone.utc)
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


# ------------------------------------------------------------------ the walk

def _compare(left: dict, right: dict, rules: Rules, path: str, outcome: Outcome) -> None:
    lk, rk = left.get("k"), right.get("k")
    if lk == "opaque" or rk == "opaque":
        outcome.unknown.append(path)
        return

    if lk in ABSENT and rk in ABSENT:
        if lk == rk or {lk, rk} == {"none", "null"} or rules.on("null_undefined_equal"):
            return
        _add(outcome, path, left, right, f"{lk} vs {rk}")
        return

    if lk == "bool" and rk == "bool":
        if left["v"] != right["v"]:
            _add(outcome, path, left, right, "different booleans")
        return

    if lk == "int" and rk == "int":
        if left["v"] != right["v"]:
            _add(outcome, path, left, right, "different numbers")
        return
    if lk == "int" and rk == "float":
        reason = _int_and_float(left["v"], right, rules)
        if reason:
            _add(outcome, path, left, right, reason)
        return
    if lk == "float" and rk == "int":
        reason = _int_and_float(right["v"], left, rules)
        if reason:
            _add(outcome, path, left, right, reason)
        return
    if lk == "float" and rk == "float":
        reason = _floats(left, right, rules)
        if reason:
            _add(outcome, path, left, right, reason)
        return

    if lk == "str" and rk == "str":
        a, b = text_value(left), text_value(right)
        if a != b and not (rules.on("unicode_nfc_equal")
                           and unicodedata.normalize("NFC", a) == unicodedata.normalize("NFC", b)):
            _add(outcome, path, left, right, "different text")
        return

    if "decimal" in (lk, rk):
        if lk == rk == "decimal":
            if left["v"] != right["v"]:
                _add(outcome, path, left, right, "different decimals")
            return
        if rules.on("decimal_number_equal"):
            a, b = _decimal_of(left), _decimal_of(right)
            if a is not None and b is not None and a == b:
                return
        _add(outcome, path, left, right, f"{lk} vs {rk}")
        return

    if lk in SEQUENCES and rk in SEQUENCES:
        if lk != rk and not rules.on("sequence_kinds_equal"):
            _add(outcome, path, left, right, f"{lk} vs {rk}")
            return
        _sequence(left["items"], right["items"], rules, path, outcome, left, right)
        return

    if lk == "set" and rk == "set":
        _unordered(left["items"], right["items"], rules, path, outcome, left, right)
        return
    if {lk, rk} <= {"set", "list", "tuple"}:
        if rules.on("collection_kinds_equal"):
            _unordered(left["items"], right["items"], rules, path, outcome, left, right)
        else:
            _add(outcome, path, left, right, f"{lk} vs {rk}")
        return

    if lk == "map" and rk == "map":
        _mapping(left["entries"], right["entries"], rules, path, outcome)
        return

    if lk == "object" and rk == "object":
        if left["type"] != right["type"]:
            _add(outcome, path, left, right, "different types")
            return
        _mapping([[{"k": "str", "v": n}, v] for n, v in left["fields"]],
                 [[{"k": "str", "v": n}, v] for n, v in right["fields"]], rules, path, outcome)
        return

    if lk == "bytes" and rk == "bytes":
        if left["hex"] != right["hex"]:
            _add(outcome, path, left, right, "different bytes")
        return

    if lk in ("instant", "datetime", "date") and rk in ("instant", "datetime", "date"):
        if lk == rk and lk != "instant":
            if left["text"] != right["text"]:
                _add(outcome, path, left, right, f"different {lk}s")
            return
        if lk != rk and not rules.on("instant_equal"):
            _add(outcome, path, left, right, f"{lk} vs {rk}")
            return
        if _instant_us(left) != _instant_us(right):
            _add(outcome, path, left, right, "different instants")
        return

    if lk == "error" and rk == "error":
        if not rules.errors_match(left["name"], right["name"]):
            _add(outcome, path, left, right, "different errors")
        if rules.on("error_messages_exact") and left["message"] != right["message"]:
            _add(outcome, path + ".message", left, right, "different error messages")
        return
    if lk == "error" or rk == "error":
        _add(outcome, path, left, right, "error vs value")
        return

    if lk == "hole" and rk == "hole":
        return
    _add(outcome, path, left, right, f"{lk} vs {rk}")


def _sequence(a: list, b: list, rules: Rules, path: str, outcome: Outcome,
              left: dict, right: dict) -> None:
    for index, (x, y) in enumerate(zip(a, b)):
        _compare(x, y, rules, _step(path, index), outcome)
    if len(a) != len(b):
        _add(outcome, path, left, right, f"{len(a)} items vs {len(b)} items")


def _matching_size(edges: list[list[int]], right_size: int, *, require_all=False) -> int:
    """Find the size of a maximum one-to-one pairing."""
    count = 0
    left_match = [-1] * len(edges)
    right_match = [-1] * right_size
    for start in range(len(edges)):
        pending = [start]
        visited = {start}
        parent: dict[int, int] = {}
        target = -1
        for i in pending:
            for j in edges[i]:
                if j in parent:
                    continue
                parent[j] = i
                owner = right_match[j]
                if owner < 0:
                    target = j
                    break
                if owner not in visited:
                    visited.add(owner)
                    pending.append(owner)
            if target >= 0:
                break
        if target < 0:
            if require_all:
                break
            continue
        count += 1
        while target >= 0:
            i = parent[target]
            previous = left_match[i]
            left_match[i] = target
            right_match[target] = i
            target = previous
    return count


def _perfect_matching(edges: list[list[int]], right_size: int) -> bool:
    """Find a one-to-one pairing, including when equality is non-transitive."""
    return len(edges) == right_size and _matching_size(edges, right_size, require_all=True) == right_size


def _unordered(a: list, b: list, rules: Rules, path: str, outcome: Outcome,
               left: dict, right: dict) -> None:
    if len(a) != len(b):
        _add(outcome, path, left, right, "different items")
        return
    # Fast path for the ordinary case. A failed greedy pairing is not proof
    # of a difference: tolerances can make more than one partner eligible.
    remaining = list(b)
    for x in a:
        for i, y in enumerate(remaining):
            if compare(x, y, rules).equal:
                del remaining[i]
                break
        else:
            break
    else:
        return
    # For a homogeneous primitive kind with transitive equality, a greedy
    # miss is conclusive. Avoid constructing a quadratic graph for the
    # common case of a large, nearly identical but different collection.
    kind = a[0].get("k")
    if (kind in {"int", "bool", "str", "bytes", "decimal", "float"}
            and not (kind == "float" and rules.on("float_tolerance"))
            and all(item.get("k") == kind for items in (a, b) for item in items)):
        _add(outcome, path, left, right, "different items")
        return
    exact, possible = [], []
    for x in a:
        known, maybe = [], []
        for j, y in enumerate(b):
            probe = compare(x, y, rules)
            if probe.equal:
                known.append(j)
            elif probe.unknown and not probe.differences:
                maybe.append(j)
        exact.append(known)
        possible.append(known + maybe)
    if _perfect_matching(exact, len(b)):
        return
    if _perfect_matching(possible, len(b)):
        outcome.unknown.append(path)
        return
    _add(outcome, path, left, right, "different items")


def _absent(tree: dict) -> bool:
    return tree.get("k") in ABSENT


def _contains_opaque(value: Any) -> bool:
    if isinstance(value, dict):
        return value.get("k") == "opaque" or any(_contains_opaque(v) for v in value.values())
    if isinstance(value, list):
        return any(_contains_opaque(v) for v in value)
    return False


def _matching_entries(a: list, b: list, candidates: list[list[int]],
                      rules: Rules) -> str:
    """Resolve colliding equivalent keys by matching entire entries, not just keys."""
    exact, possible = [], []
    for i, (_, value) in enumerate(a):
        known, maybe = [], []
        for j in candidates[i]:
            probe = compare(value, b[j][1], rules)
            if probe.equal:
                known.append(j)
            elif probe.unknown and not probe.differences:
                maybe.append(j)
        exact.append(known)
        possible.append(known + maybe)
    size = len(b)
    if rules.on("missing_equals_null") and any(_absent(value) for entries in (a, b) for _, value in entries):
        # An absent value on either side may be left unmatched. Dummy slots
        # model this without letting one present entry satisfy two entries.
        size += len(a)
        for i, (_, value) in enumerate(a):
            if _absent(value):
                exact[i].append(len(b) + i)
                possible[i].append(len(b) + i)
        dummy_right = list(range(len(b), size))
        for j, (_, value) in enumerate(b):
            edge = [j, *dummy_right] if _absent(value) else dummy_right
            exact.append(edge)
            possible.append(edge)
    if _perfect_matching(exact, size):
        return "same"
    if _perfect_matching(possible, size):
        return "incomplete"
    return "different"


def _ordered_matching_entries(a: list, b: list, candidates: list[list[int]],
                              rules: Rules) -> str:
    """Align colliding keys in order, omitting only optional absent entries.

    Preserve all matchable key occurrences: the missing-key rule cannot
    erase two present entries just to hide a value or key-order difference.
    Each frontier stores the best definite and possible pair counts; a
    sparse frontier avoids a full grid for ordinary wide records.
    """
    required_pairs = _matching_size(candidates, len(b))
    row: dict[int, tuple[int, int]] = {0: (0, 0)}

    def merge(into: dict[int, tuple[int, int]], j: int, exact: int, possible: int) -> None:
        if possible < 0:
            return
        old = into.get(j, (-1, -1))
        into[j] = (max(old[0], exact), max(old[1], possible))

    for i in range(len(a) + 1):
        pending = list(row)
        heapq.heapify(pending)
        next_row: dict[int, tuple[int, int]] = {}
        options = set(candidates[i]) if i < len(a) else set()
        while pending:
            j = heapq.heappop(pending)
            exact, possible = row[j]
            if j < len(b) and _absent(b[j][1]):
                if j + 1 not in row:
                    heapq.heappush(pending, j + 1)
                merge(row, j + 1, exact, possible)
            if i == len(a):
                continue
            if _absent(a[i][1]):
                merge(next_row, j, exact, possible)
            if j in options:
                probe = compare(a[i][1], b[j][1], rules)
                if probe.equal:
                    merge(next_row, j + 1, exact + 1 if exact >= 0 else -1, possible + 1)
                elif probe.unknown and not probe.differences:
                    merge(next_row, j + 1, -1, possible + 1)
        if i == len(a):
            exact, possible = row.get(len(b), (-1, -1))
            if exact == required_pairs:
                return "same"
            if possible == required_pairs:
                return "incomplete"
            break
        row = next_row
        if not row:
            break
    return "different"


def _mapping(a: list, b: list, rules: Rules, path: str, outcome: Outcome) -> None:
    # Ordinary records have string keys. Keep a linear indexed path for wide
    # records, but retain every key occurrence after normalization.
    indexed = (len(a) >= 16 and len(b) >= 16
               and all(k.get("k") == "str" and isinstance(k.get("v"), str) and "cps" not in k
                       for k, _ in a)
               and all(k.get("k") == "str" and isinstance(k.get("v"), str) and "cps" not in k
                       for k, _ in b))
    if indexed:
        key_text = text_value
        if rules.on("unicode_nfc_equal"):
            def key_text(key: dict) -> str:
                return unicodedata.normalize("NFC", text_value(key))
        by_text: dict[str, list[int]] = {}
        for i, (key, _) in enumerate(b):
            by_text.setdefault(key_text(key), []).append(i)
        candidates = [by_text.get(key_text(key), []) for key, _ in a]
    else:
        # Missing opaque keys cannot be proven absent; retain uncertainty.
        if any(_contains_opaque(key) for key, _ in a + b):
            outcome.unknown.append(path)
            return
        key_rules = Rules(rules.names & {"unicode_nfc_equal"})
        candidates = [[j for j, (k, _) in enumerate(b) if compare(key, k, key_rules).equal]
                      for key, _ in a]

    ignore_order = rules.on("key_order_ignored")
    optional = rules.on("missing_equals_null") and any(
        _absent(value) for entries in (a, b) for _, value in entries)
    ordered_failure = False
    if ignore_order or optional:
        # Duplicate or observationally equivalent keys need a one-to-one
        # pairing of entries. For unique keys the fast path below is enough.
        seen = set()
        ambiguous = False
        for options in candidates:
            if len(options) > 1 or any(j in seen for j in options):
                ambiguous = True
                break
            seen.update(options)
        if ambiguous:
            status = (_matching_entries(a, b, candidates, rules) if ignore_order
                      else _ordered_matching_entries(a, b, candidates, rules))
            if status == "same":
                return
            if status == "incomplete":
                outcome.unknown.append(path)
                return
            ordered_failure = not ignore_order

    difference_count = len(outcome.differences)
    matched_right: list[int] = []
    used: set[int] = set()
    for (key, value), options in zip(a, candidates):
        j = next((j for j in options if j not in used), None)
        here = _step(path, key)
        if j is None:
            if rules.on("missing_equals_null") and _absent(value):
                continue
            _add(outcome, here, value, None, "key only on the left")
            continue
        matched_right.append(j)
        used.add(j)
        _compare(value, b[j][1], rules, here, outcome)
    for j, (key, value) in enumerate(b):
        if j in used:
            continue
        if rules.on("missing_equals_null") and _absent(value):
            continue
        _add(outcome, _step(path, key), None, value, "key only on the right")
    if not rules.on("key_order_ignored") and matched_right != sorted(matched_right):
        left_keys = [_key_text(b[j][0]) for j in matched_right]
        right_keys = [_key_text(b[j][0]) for j in sorted(matched_right)]
        if len(outcome.differences) < MAX_DIFFERENCES:
            outcome.differences.append(Difference(
                path, "keys " + ", ".join(left_keys), "keys " + ", ".join(right_keys),
                "key order differs"))
    if ordered_failure and len(outcome.differences) == difference_count:
        _add(outcome, path, {"k": "map", "entries": a}, {"k": "map", "entries": b},
             "equivalent key entries cannot be aligned in order")
