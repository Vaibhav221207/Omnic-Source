"""The comparison operation: run the same inputs on two sides and report every difference.

Language-neutral: a side is a file plus the command that starts its observer
(chosen by the adapters package). Outcomes and exit codes are in
docs/VERIFY.md; "incomplete" is never reported as "no difference".
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import islice
from pathlib import Path
from typing import Any

from omnic.errors import EXIT_DIFFERENT, EXIT_INCOMPLETE, EXIT_OK, UsageError, WorkerCrashed
from omnic.verify import inputs as inputs_mod
from omnic.verify.compare import Difference, Outcome, compare
from omnic.verify.contract import Contract, Rules
from omnic.verify.observer import CallTimedOut, Observer


def validate_timeout(timeout: Any, *, allow_zero: bool = False, where: str = "timeout") -> None:
    """Reject values the platform cannot pass to a timed wait."""
    if (isinstance(timeout, bool) or not isinstance(timeout, (int, float))
            or not 0 <= timeout <= threading.TIMEOUT_MAX
            or (not allow_zero and timeout == 0)):
        qualifier = "nonnegative" if allow_zero else "positive"
        raise UsageError(f"{where} must be a {qualifier} finite number of seconds within the platform limit")


@dataclass(frozen=True)
class SideSpec:
    file: Path
    language: str
    argv: tuple[str, ...]
    env: tuple[tuple[str, str], ...] = ()


@dataclass
class Settings:
    functions: list[str] = field(default_factory=list)  # "name" or "left_name=right_name"
    generate: int = 0
    seed: int = 0
    timeout: float = 10.0
    max_shrink: int = 0


@dataclass
class Call:
    kind: str  # "same", "different", "incomplete"
    left: dict | None = None
    right: dict | None = None
    outcome: Outcome | None = None
    reason: str = ""


class Session:
    """Two running observers and the contract; runs one input at a time."""

    def __init__(self, left: SideSpec, right: SideSpec, contract: Contract, timeout: float,
                 cwd: Path | None = None) -> None:
        self.specs = (left, right)
        self.contract = contract
        self.timeout = timeout
        self.observers = [Observer(s.argv, s.env, s.file, cwd) for s in (left, right)]

    def __enter__(self) -> "Session":
        self._start_observers()
        return self

    def _start_observers(self) -> None:
        try:
            for observer in self.observers:
                observer.start()
        except BaseException:
            self.close()
            raise

    def _reset_observers(self) -> None:
        # Once only one call is observed, their process state may no longer match.
        self.close()
        self._start_observers()

    def __exit__(self, *_exc: Any) -> None:
        self.close()

    def close(self) -> None:
        for observer in self.observers:
            observer.close()

    @property
    def output_lines(self) -> int:
        return sum(o.output_lines for o in self.observers)

    def _ask(self, index: int, request: dict) -> tuple[dict | None, str]:
        observer = self.observers[index]
        side = ("left", "right")[index]
        try:
            reply = observer.request(request, self.timeout)
        except (CallTimedOut, WorkerCrashed) as why:
            return None, f"{side} side ({self.specs[index].language}): {why}"
        if "failure" in reply:
            raise UsageError(f"{self.specs[index].file.name}: {reply['failure']}")
        if "unrepresentable" in reply:
            return None, (f"input cannot be represented on the {side} side "
                          f"({self.specs[index].language}): {reply['unrepresentable']}")
        return reply, ""

    def call(self, pair: tuple[str, str], args: list) -> Call:
        left, why = self._ask(0, {"op": "call", "function": pair[0], "args": args})
        if left is None:
            self._reset_observers()
            return Call("incomplete", reason=why)
        right, why = self._ask(1, {"op": "call", "function": pair[1], "args": args})
        if right is None:
            self._reset_observers()
            return Call("incomplete", left, reason=why)
        rules = self.contract.for_function(pair[0])
        if pair[1] in self.contract.per_function and pair[0] not in self.contract.per_function:
            rules = self.contract.for_function(pair[1])
        outcome = compare_calls(left, right, rules)
        if outcome.differences:
            return Call("different", left, right, outcome)
        if outcome.unknown:
            return Call("incomplete", left, right, outcome,
                        "cannot be compared faithfully at " + ", ".join(outcome.unknown))
        return Call("same", left, right, outcome)


def compare_calls(left: dict, right: dict, rules: Rules) -> Outcome:
    total = Outcome([], [])
    if left["awaited"] != right["awaited"] and not rules.on("async_equal"):
        total.differences.append(Difference(
            "result", "awaited" if left["awaited"] else "not awaited",
            "awaited" if right["awaited"] else "not awaited", "awaited on one side only"))
    part = compare(left["result"], right["result"], rules, "result")
    total.differences += part.differences
    total.unknown += part.unknown
    same_side = Rules()
    for i, (lb, la, rb, ra) in enumerate(zip(left.get("args_before", []), left.get("args_after", []),
                                             right.get("args_before", []), right.get("args_after", []))):
        place = f"argument {i + 1} after the call"
        left_changed = not compare(lb, la, same_side).equal
        right_changed = not compare(rb, ra, same_side).equal
        if left_changed and right_changed:
            part = compare(la, ra, rules, place)
            total.differences += part.differences
            total.unknown += part.unknown
        elif left_changed or right_changed:
            total.differences.append(Difference(
                place, "changed by the call" if left_changed else "unchanged",
                "changed by the call" if right_changed else "unchanged",
                "the input is changed on one side only"))
    return total


def signatures(outcome: Outcome) -> set[tuple[str, str]]:
    return {(re.sub(r"\[\d+\]", "[*]", d.path), d.reason) for d in outcome.differences}


def pair_functions(left: list[str], right: list[str], wanted: list[str]) -> tuple[list, list, list]:
    """Return (pairs, only_left, only_right)."""
    if wanted:
        pairs = []
        for item in wanted:
            a, _, b = item.partition("=")
            b = b or _match(a, right)
            if a not in left:
                raise UsageError(f"no function {a!r} on the left side; found: {', '.join(left) or 'none'}")
            if b not in right:
                raise UsageError(f"no function {b or a!r} on the right side; found: {', '.join(right) or 'none'}")
            pairs.append((a, b))
        return pairs, [], []
    pairs = [(a, _match(a, right)) for a in left if _match(a, right)]
    used = {b for _, b in pairs}
    return pairs, [a for a in left if not _match(a, right)], [b for b in right if b not in used]


def _plain(name: str) -> str:
    return name.replace("_", "").lower()


def _match(name: str, others: list[str]) -> str:
    if name in others:
        return name
    found = [o for o in others if _plain(o) == _plain(name)]
    return found[0] if len(found) == 1 else ""


@dataclass
class Result:
    summary: dict
    findings: list[dict]
    history: list[dict] = field(default_factory=list)

    @property
    def exit_code(self) -> int:
        return self.summary["exit_code"]


def verify(left: SideSpec, right: SideSpec, given: list[inputs_mod.Input], contract: Contract,
           settings: Settings, progress: Any = None) -> Result:
    with Session(left, right, contract, settings.timeout) as session:
        lo, ro = session.observers
        pairs, only_left, only_right = pair_functions(lo.functions, ro.functions, settings.functions)
        if not pairs:
            raise UsageError("no function has a twin on the other side; name pairs with "
                             "--function LEFT=RIGHT")
        work = _assign(given, pairs)
        seeds = list(work)
        if settings.generate:
            made = inputs_mod.generate([i for _, i in seeds], settings.generate, settings.seed)
            work += [(_pair_of(i.function, pairs), i) for i in made]
        incomplete: list[dict] = []
        for pair in pairs:
            if not any(p == pair for p, _ in work):
                incomplete.append({"function": pair[0], "input": None,
                                   "reason": "no inputs were given for this function"})
        counts = {"given": len(seeds), "generated": len(work) - len(seeds), "run": 0,
                  "same": 0, "different": 0, "incomplete": 0}
        raw_findings = []
        for number, (pair, item) in enumerate(work, 1):
            if progress:
                progress(number, len(work))
            result = session.call(pair, item.args)
            counts[result.kind] += 1
            if result.kind != "incomplete":
                counts["run"] += 1
            if result.kind == "incomplete":
                incomplete.append({"function": pair[0], "input": item.args, "origin": item.origin,
                                   "reason": result.reason})
            elif result.kind == "different":
                raw_findings.append((number - 1, pair, item, result))
        # The primary workers are finished; no shrink attempt may use them.
        session.close()
        findings = []
        history_budget = 3000  # Extra prefix calls across the entire report.
        taken: dict[tuple, set[str]] = {}  # per pair: inputs that already are a finding
        for index, pair, item, result in raw_findings:
            held = taken.setdefault(pair, set())
            if inputs_mod.key(item.args) in held:
                continue  # the very same input twice
            # Shrinking never lands on an input another finding already holds: two
            # bugs with the same symptom must stay two findings, not merge into one.
            small, small_result, done, steps = item.args, result, False, 0
            if settings.max_shrink:
                def probe(candidate: list) -> Call:
                    with Session(left, right, contract, settings.timeout) as trial:
                        for earlier_pair, earlier in islice(work, index):
                            trial.call(earlier_pair, earlier.args)
                        return trial.call(pair, candidate)

                # A long prefix must not multiply the candidate budget without bound.
                budget = min(settings.max_shrink, history_budget // index) if index else settings.max_shrink
                small, small_result, done, steps = _shrink(probe, item.args, result, budget, held)
                history_budget -= steps * index
            held.add(inputs_mod.key(small))
            if settings.max_shrink and not done:
                incomplete.append({"function": pair[0], "input": small, "origin": item.origin,
                                   "reason": f"shrinking stopped after {steps} tries; "
                                             "the input shown may not be the smallest"})
            finding = _finding(len(findings) + 1, pair, small, item, small_result, done, steps)
            finding["history_count"] = index
            finding["shrink_requested"] = bool(settings.max_shrink)
            findings.append(finding)
        if findings:
            outcome, code = "different", EXIT_DIFFERENT
        elif incomplete or counts["run"] == 0:
            outcome, code = "incomplete", EXIT_INCOMPLETE
        else:
            outcome, code = "same", EXIT_OK
        summary = {
            "outcome": outcome,
            "exit_code": code,
            "left": _side(left, lo), "right": _side(right, ro),
            "pairs": [list(p) for p in pairs],
            "only_left": only_left, "only_right": only_right,
            "inputs": counts,
            "findings": len(findings),
            "incomplete": incomplete,
            "contract": contract.source,
            "seed": settings.seed,
            "user_output_lines": session.output_lines,
        }
        longest = max((f["history_count"] for f in findings), default=0)
    history = [{"functions": list(pair), "args": item.args} for pair, item in work[:longest]]
    return Result(summary, findings, history)


def _side(spec: SideSpec, observer: Observer) -> dict:
    return {"file": str(spec.file), "language": spec.language, "runtime": observer.runtime,
            "functions": observer.functions}


def _pair_of(name: str | None, pairs: list[tuple[str, str]]) -> tuple[str, str]:
    if name is None:
        if len(pairs) == 1:
            return pairs[0]
        raise UsageError("the inputs file must name the function for each line when more than "
                         "one function is compared: {\"function\": NAME, \"args\": [...]}")
    for pair in pairs:
        if name in pair:
            return pair
    for pair in pairs:
        if _plain(name) in (_plain(pair[0]), _plain(pair[1])):
            return pair
    raise UsageError(f"inputs name function {name!r}, which is not compared "
                     f"(compared: {', '.join(p[0] for p in pairs)})")


def _assign(given: list[inputs_mod.Input], pairs: list) -> list:
    return [(_pair_of(item.function, pairs), item) for item in given]


def _shrink(probe: Callable[[list], Call], args: list, result: Call,
            budget: int, avoid: set[str]) -> tuple[list, Call, bool, int]:
    first = result.outcome.differences[0]
    target = (re.sub(r"\[\d+\]", "[*]", first.path), first.reason)
    current, current_result, steps = args, result, 0
    while True:
        for candidate in inputs_mod.smaller_args(current):
            if inputs_mod.key(candidate) in avoid:
                continue
            if steps >= budget:
                return current, current_result, False, steps
            steps += 1
            try:
                attempt = probe(candidate)
            except WorkerCrashed:
                return current, current_result, False, steps
            if attempt.kind == "different" and target in signatures(attempt.outcome):
                current, current_result = candidate, attempt
                break
        else:
            return current, current_result, True, steps


def _finding(number: int, pair: tuple[str, str], small: list, item: inputs_mod.Input,
             result: Call, done: bool, steps: int) -> dict:
    def side(reply: dict) -> dict:
        return {"result": reply["result"], "text": reply.get("text", ""),
                "awaited": reply["awaited"], "args_after": reply.get("args_after", [])}
    return {
        "id": f"F{number}",
        "function": {"left": pair[0], "right": pair[1]},
        "input": small,
        "original_input": item.args,
        "origin": item.origin,
        "left": side(result.left),
        "right": side(result.right),
        "differences": [d.as_json() for d in result.outcome.differences],
        "symptom": f"{pair[0]}: {result.outcome.differences[0].path}: {result.outcome.differences[0].reason}",
        "shrunk": done,
        "shrink_tries": steps,
    }


def replay(left: SideSpec, right: SideSpec, finding: dict, contract: Contract,
           timeout: float, *, history: list[dict] | None = None) -> tuple[int, Call]:
    pair = (finding["function"]["left"], finding["function"]["right"])
    count = finding.get("history_count", 0)
    history = [] if history is None else history
    if not isinstance(history, list) or type(count) is not int or not 0 <= count <= len(history):
        raise UsageError("invalid call history in findings")
    prefix = history[:count]
    for entry in prefix:
        functions = entry.get("functions") if isinstance(entry, dict) else None
        if (not isinstance(functions, list) or len(functions) != 2
                or not all(isinstance(name, str) and name for name in functions)
                or not isinstance(entry.get("args"), list)):
            raise UsageError("invalid call history entry in findings")
        inputs_mod.check_values(entry["args"], "findings call history")
    with Session(left, right, contract, timeout) as session:
        for entry in prefix:
            session.call(tuple(entry["functions"]), entry["args"])
        result = session.call(pair, finding["input"])
    code = {"different": EXIT_DIFFERENT, "same": EXIT_OK, "incomplete": EXIT_INCOMPLETE}[result.kind]
    return code, result
