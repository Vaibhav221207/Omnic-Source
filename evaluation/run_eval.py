"""Run the detection evaluation and print a report.

    python evaluation/run_eval.py            print the report
    python evaluation/run_eval.py --json     print the raw results as JSON

Everything runs offline with the local detector in strict mode. No classifier
is used and nothing is sent anywhere.

Each case in evaluation/cases has hand-written labels in labels.json: the
intended language of every statement (or "needs-explicit" when a statement
gives no reliable clue), and the expected output. The script compares Omnic's
inspection with the labels and reports the outcomes separately, because they
mean different things:

* correct, accepted        Omnic chose the intended language.
* WRONG, accepted          Omnic chose a different language and would run it.
* clear but rejected       The intent is clear to a reader; Omnic asked anyway.
* expected rejection       The statement is ambiguous and Omnic asked.
* ambiguous but decided    Labelled ambiguous; Omnic chose a language anyway.
* boundary failure         Omnic split the statements differently.

Read evaluation/README.md before quoting any number from this report.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "src"))

from omnic import __version__  # noqa: E402
from omnic.adapters import default_registry  # noqa: E402
from omnic.plan import build_plan  # noqa: E402

ASK = "needs-explicit"
EITHER = "either"  # any language is correct
CONTEXT = "context:"  # the language a careful reader infers from the surrounding code
OUTCOMES = [
    ("correct", "Correct choices that strict mode accepts"),
    ("wrong", "WRONG choices that strict mode accepts"),
    ("clear_rejected", "Clear cases that strict mode rejects"),
    ("expected_rejection", "Expected rejections of ambiguous statements"),
    ("ambiguous_decided", "Ambiguous statements that were decided anyway"),
    ("boundary", "Statements with a boundary failure"),
    ("context_correct", "Context-only statements chosen as a reader would"),
    ("context_wrong", "Context-only statements chosen DIFFERENTLY from a reader"),
    ("context_asked", "Context-only statements Omnic asked about"),
]


def locate(lines: list[str], labels: list[list]) -> list[tuple[int, int, str]]:
    """Turn [first line text, line count, language] into (start, end, language)."""
    located = []
    cursor = 0
    for text, count, language in labels:
        for index in range(cursor, len(lines)):
            if lines[index].strip() == text.strip():
                located.append((index + 1, index + count, language))
                cursor = index + count
                break
        else:
            raise SystemExit(f"label error: no line reads {text!r} after line {cursor}")
    return located


def evaluate_case(path: Path, label: dict, registry) -> dict:
    text = path.read_text(encoding="utf-8")
    expected = locate(text.split("\n"), label["statements"])
    plan = build_plan(text, str(path), registry)
    found = [s for s in plan.statements]
    statements = []
    used: set[int] = set()
    for start, end, language in expected:
        # A detected statement matches when it ends on the same line and the
        # labelled first code line lies inside it (it may start earlier when
        # it includes a leading comment).
        match = next(
            (s for s in found
             if s.index not in used and s.end_line == end and s.start_line <= start <= s.end_line),
            None,
        )
        if match is None:
            outcome, chosen, method = "boundary", None, None
        else:
            used.add(match.index)
            chosen, method = match.language, match.method
            decided = match.status == "resolved"
            if language == ASK:
                outcome = "ambiguous_decided" if decided else "expected_rejection"
            elif language == EITHER:
                outcome = "correct" if decided else "clear_rejected"
            elif language.startswith(CONTEXT):
                intended = language[len(CONTEXT):]
                if not decided:
                    outcome = "context_asked"
                else:
                    outcome = "context_correct" if chosen == intended else "context_wrong"
            elif not decided:
                outcome = "clear_rejected"
            else:
                outcome = "correct" if chosen == language else "wrong"
        statements.append({
            "line": start, "end_line": end, "expected": language,
            "chosen": chosen, "method": method, "outcome": outcome,
        })
    extra = [s.start_line for s in found if s.index not in used]
    should_run = label["stdout"] is not None
    result = {
        "case": path.name,
        "note": label["note"],
        "statements": statements,
        "extra_statements": extra,
        "accepted": plan.runnable,
        "expected_to_run": should_run,
        "output_ok": None,
    }
    if plan.runnable:
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8")
        completed = subprocess.run(
            [sys.executable, "-m", "omnic", "run", str(path), "--offline"],
            capture_output=True, text=True, encoding="utf-8", env=env, timeout=120,
        )
        result["exit_code"] = completed.returncode
        result["stdout"] = completed.stdout
        if should_run:
            result["output_ok"] = completed.returncode == 0 and completed.stdout == label["stdout"]
    return result


def run() -> dict:
    labels = json.loads((HERE / "labels.json").read_text(encoding="utf-8"))["cases"]
    on_disk = sorted(path.name for path in (HERE / "cases").glob("*.poly"))
    if on_disk != sorted(labels):
        raise SystemExit("label error: cases on disk and in labels.json differ")
    registry = default_registry()
    try:
        cases = [evaluate_case(HERE / "cases" / name, labels[name], registry) for name in on_disk]
    finally:
        registry.close()
    totals = {key: 0 for key, _ in OUTCOMES}
    for case in cases:
        for statement in case["statements"]:
            totals[statement["outcome"]] += 1
    programs = {
        "total": len(cases),
        "expected_to_run": sum(c["expected_to_run"] for c in cases),
        "accepted_with_expected_output": sum(bool(c["output_ok"]) for c in cases),
        "expected_to_run_but_rejected": sum(c["expected_to_run"] and not c["accepted"] for c in cases),
        "accepted_with_wrong_output": sum(c["output_ok"] is False for c in cases),
        "expected_rejection_and_rejected": sum(not c["expected_to_run"] and not c["accepted"] for c in cases),
        "expected_rejection_but_accepted": sum(not c["expected_to_run"] and c["accepted"] for c in cases),
    }
    runtimes = {a.name: a.find_runtime().version for a in registry}
    return {"omnic_version": __version__, "runtimes": runtimes, "totals": totals,
            "programs": programs, "cases": cases}


def render(results: dict) -> str:
    totals, programs = results["totals"], results["programs"]
    count = sum(totals.values())
    out = [
        f"Omnic {results['omnic_version']}, strict mode, offline. "
        + ", ".join(f"{name} {version}" for name, version in results["runtimes"].items()),
        "",
        f"Statements ({count} labelled in {programs['total']} programs)",
    ]
    out += [f"  {totals[key]:>3}  {title}" for key, title in OUTCOMES]
    out += [
        "",
        f"Whole programs ({programs['total']})",
        f"  {programs['accepted_with_expected_output']:>3}  accepted and produced the expected output "
        f"(of {programs['expected_to_run']} expected to run)",
        f"  {programs['expected_to_run_but_rejected']:>3}  expected to run but rejected",
        f"  {programs['accepted_with_wrong_output']:>3}  accepted but produced different output",
        f"  {programs['expected_rejection_and_rejected']:>3}  contain an ambiguous statement and were rejected, as expected",
        f"  {programs['expected_rejection_but_accepted']:>3}  contain an ambiguous statement but were accepted",
        "",
        "Statements that were not simply correct:",
    ]
    listed = False
    for case in results["cases"]:
        for statement in case["statements"]:
            if statement["outcome"] in ("correct", "expected_rejection", "context_correct"):
                continue
            listed = True
            out.append(
                f"  {case['case']}:{statement['line']}  {statement['outcome']}  "
                f"expected {statement['expected']}, chose {statement['chosen']} ({statement['method']})"
            )
        if case["extra_statements"]:
            listed = True
            out.append(f"  {case['case']}: unlabelled statements detected at lines {case['extra_statements']}")
    if not listed:
        out.append("  none")
    return "\n".join(out)


if __name__ == "__main__":
    results = run()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(results, indent=2, ensure_ascii=False) if "--json" in sys.argv else render(results))
