"""Equivalence contracts: the explicit opt-outs from strict comparison.

Strict is the default (docs/VERIFY.md). Every rule here is something a user
writes into a contract file to say "these two results count as equal for me".
The same names are used by the semantic catalogue (evaluation/semantics) to
say how each known trap should be treated, so this list is the one source.

This module knows nothing about any language: rules talk about value kinds
(int, float, none, null, undefined, map, ...) that every observer produces.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from omnic.errors import UsageError

# Name -> meaning. "real_difference" is a label for the catalogue, not a rule
# a user can switch on: no contract may hide a real difference.
CONTRACT_RULES: dict[str, str] = {
    "real_difference": "Different behaviour. Always reported; no contract rule may hide it.",
    "int_float_equal": "A whole-valued float equals the same integer.",
    "float_tolerance": "Floats equal within a stated absolute or relative tolerance.",
    "negative_zero_equal": "-0 equals 0.",
    "bigint_number_equal": "An exact integer equals a float that holds the value it rounds to.",
    "null_undefined_equal": "The absent-value kinds none, null and undefined are equal.",
    "missing_equals_null": "A missing key or property equals one holding none, null or undefined.",
    "key_order_ignored": "Mappings with the same entries in a different order are equal.",
    "sequence_kinds_equal": "Tuples and lists with the same items are equal.",
    "collection_kinds_equal": "A set equals a list or tuple with the same items, in any order.",
    "unicode_nfc_equal": "Strings equal after Unicode NFC normalisation.",
    "error_messages_exact": "Thrown errors must also have exactly the same message.",
    "error_kinds_mapped": "Both sides fail; a stated table maps one side's error names to the other's.",
    "instant_equal": "Naive date-times and dates equal an instant when read as UTC.",
    "decimal_number_equal": "An exact decimal equals a float or text with the same decimal value.",
    "async_equal": "An awaited result equals the same plain result.",
    "text_form_ignored": "The values are the same; only how each language prints or names them differs, so a value comparison reports nothing.",
}

USER_RULES = frozenset(CONTRACT_RULES) - {"real_difference", "text_form_ignored"}


@dataclass(frozen=True)
class Rules:
    """The rules that apply to one function."""

    names: frozenset[str] = frozenset()
    absolute: float = 0.0
    relative: float = 0.0
    error_kinds: tuple[tuple[str, str], ...] = ()

    def on(self, name: str) -> bool:
        return name in self.names

    def errors_match(self, left: str, right: str) -> bool:
        if left == right:
            return True
        if not self.on("error_kinds_mapped"):
            return False
        for a, b in self.error_kinds:
            if (a in ("*", left)) and (b in ("*", right)):
                return True
        return False


@dataclass
class Contract:
    """A whole contract file: rules for every function plus per-function extras."""

    base: Rules = field(default_factory=Rules)
    per_function: dict[str, Rules] = field(default_factory=dict)
    source: dict[str, Any] = field(default_factory=dict)

    def for_function(self, name: str) -> Rules:
        return self.per_function.get(name, self.base)

    @classmethod
    def strict(cls) -> "Contract":
        return cls()

    @classmethod
    def from_file(cls, path: Path) -> "Contract":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except OSError as error:
            raise UsageError(f"cannot read contract {path}: {error.strerror}") from None
        except json.JSONDecodeError as error:
            raise UsageError(f"contract {path} is not valid JSON: {error}") from None
        return cls.from_data(data, str(path))

    @classmethod
    def from_data(cls, data: Any, where: str = "contract") -> "Contract":
        if not isinstance(data, dict):
            raise UsageError(f"{where}: a contract is a JSON object")
        known = {"rules", "float_tolerance", "error_kinds", "functions"}
        unknown = sorted(set(data) - known)
        if unknown:
            raise UsageError(f"{where}: unknown contract field(s): {', '.join(unknown)}")
        base = _rules(data, Rules(), where)
        per_function = {}
        functions = data.get("functions", {})
        if not isinstance(functions, dict):
            raise UsageError(f"{where}: 'functions' must map function names to rules")
        for name, extra in functions.items():
            if not isinstance(extra, dict):
                raise UsageError(f"{where}: functions.{name} must be an object")
            bad = sorted(set(extra) - (known - {"functions"}))
            if bad:
                raise UsageError(f"{where}: functions.{name}: unknown field(s): {', '.join(bad)}")
            per_function[name] = _rules(extra, base, f"{where}: functions.{name}")
        return cls(base, per_function, data)


def _rules(data: dict, inherit: Rules, where: str) -> Rules:
    names = set(inherit.names)
    listed = data.get("rules", [])
    if not isinstance(listed, list) or not all(isinstance(n, str) for n in listed):
        raise UsageError(f"{where}: 'rules' must be a list of rule names")
    for name in listed:
        if name not in USER_RULES:
            raise UsageError(
                f"{where}: unknown rule {name!r}; known rules: {', '.join(sorted(USER_RULES))}")
        names.add(name)
    absolute, relative = inherit.absolute, inherit.relative
    if "float_tolerance" in data:
        tolerance = data["float_tolerance"]
        if not isinstance(tolerance, dict) or set(tolerance) - {"absolute", "relative"}:
            raise UsageError(f"{where}: float_tolerance is {{\"absolute\": x, \"relative\": y}}")
        absolute = _non_negative(tolerance.get("absolute", 0), where)
        relative = _non_negative(tolerance.get("relative", 0), where)
        names.add("float_tolerance")
    elif "float_tolerance" in listed:
        raise UsageError(f"{where}: rule float_tolerance needs a float_tolerance object")
    kinds = inherit.error_kinds
    if "error_kinds" in data:
        table = data["error_kinds"]
        if not isinstance(table, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in table.items()):
            raise UsageError(f"{where}: error_kinds maps error names to error names")
        kinds = tuple(table.items())
        names.add("error_kinds_mapped")
    elif "error_kinds_mapped" in listed and not kinds:
        raise UsageError(f"{where}: rule error_kinds_mapped needs an error_kinds table")
    return Rules(frozenset(names), absolute, relative, kinds)


def _non_negative(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
        raise UsageError(f"{where}: tolerances are numbers of 0 or more")
    try:
        number = float(value)
    except OverflowError:
        raise UsageError(f"{where}: tolerances must be finite") from None
    if not math.isfinite(number):
        raise UsageError(f"{where}: tolerances must be finite")
    return number
