"""Run every catalogue case in the real runtimes and check the recorded results.

    python evaluation/semantics/run_probes.py                 check results, docs and omnic verify
    python evaluation/semantics/run_probes.py --verify        only hold omnic verify to the catalogue
    python evaluation/semantics/run_probes.py --only ID ...   check some cases (ids or category names)
    python evaluation/semantics/run_probes.py --write-docs    regenerate docs/semantics
    python evaluation/semantics/run_probes.py --check-sources fetch every cited page (network)

The core knows nothing about any language. A language is an entry in OBSERVERS:
a command that reads {"id", "code"} cases as JSON on stdin and prints one
lossless description per case. A case lists code and the recorded result for
each language it covers (`python`, `python_result`, `javascript`, ...). Adding
Rust or Go means adding an observer and new keys in the cases, nothing here.

There is deliberately no option that writes actual results back into the
cases: every recorded result was predicted or reviewed by a person, and the
runner fails when a runtime disagrees.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CASES = HERE / "cases"
DOCS = ROOT / "docs" / "semantics"

# Language name -> (display name, command that starts its observer).
OBSERVERS: dict[str, tuple[str, list[str]]] = {
    "python": ("Python", [sys.executable, "-X", "utf8", "-B", str(HERE / "observers" / "python_observer.py")]),
    "javascript": ("JavaScript", ["node", str(HERE / "observers" / "javascript_observer.mjs")]),
    "typescript": ("TypeScript", ["node", "--no-warnings", str(HERE / "observers" / "javascript_observer.mjs"),
                                  "--typescript"]),
}

# Runtime versions the recorded results were made with. A different version
# prints a warning; results that changed fail as usual.
RECORDED_VERSIONS = {"python": "3.14", "javascript": "24", "typescript": "24"}

SEVERITIES = ("high", "medium", "low")

# How a verifier's equivalence contract treats a case: the rule names and their
# meanings live in the product (src/omnic/verify/contract.py), so the catalogue
# and `omnic verify` can never disagree about them.
sys.path.insert(0, str(ROOT / "src"))
from omnic.verify.contract import CONTRACT_RULES  # noqa: E402

REQUIRED = ("id", "title", "input", "severity", "why", "sources", "ai_trap", "contract")


@dataclass
class Case:
    category: str
    data: dict
    code: dict[str, str] = field(default_factory=dict)
    recorded: dict[str, str] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return self.data["id"]


@dataclass
class Category:
    name: str
    title: str
    intro: str
    cases: list[Case]


def load() -> list[Category]:
    categories = []
    problems = []
    seen: set[str] = set()
    for path in sorted(CASES.glob("*.toml")):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        name = path.stem.split("-", 1)[1] if re.match(r"\d+-", path.stem) else path.stem
        cases = []
        for raw in data.get("case", []):
            where = f"{path.name}: {raw.get('id', '?')}"
            for key in REQUIRED:
                if key not in raw:
                    problems.append(f"{where}: missing {key}")
            if raw.get("id") in seen:
                problems.append(f"{where}: duplicate id")
            seen.add(raw.get("id"))
            if raw.get("severity") not in SEVERITIES:
                problems.append(f"{where}: severity must be one of {SEVERITIES}")
            if raw.get("contract") not in CONTRACT_RULES:
                problems.append(f"{where}: unknown contract rule {raw.get('contract')!r}")
            if not str(raw.get("id", "")).startswith(name + "."):
                problems.append(f"{where}: id must start with {name}.")
            case = Case(name, raw)
            for language in OBSERVERS:
                if language in raw:
                    if f"{language}_result" not in raw:
                        problems.append(f"{where}: {language} code without {language}_result")
                    case.code[language] = raw[language]
                    case.recorded[language] = raw.get(f"{language}_result", "")
            if len(case.code) < 2:
                problems.append(f"{where}: needs code for at least two languages")
            for url in raw.get("sources", []):
                if not url.startswith("https://"):
                    problems.append(f"{where}: source is not an https URL: {url}")
            cases.append(case)
        categories.append(Category(name, data.get("title", name), data.get("intro", ""), cases))
    if problems:
        raise SystemExit("Catalogue is malformed:\n  " + "\n  ".join(problems))
    return categories


def observe(language: str, cases: list[Case]) -> tuple[dict, dict[str, str]]:
    _, command = OBSERVERS[language]
    if shutil.which(command[0]) is None and not Path(command[0]).exists():
        raise SystemExit(f"{command[0]} was not found; it is needed to observe {language}.")
    env = dict(os.environ, PYTHONHASHSEED="0", PYTHONUTF8="1", TZ="UTC", LC_ALL="C.UTF-8")
    payload = json.dumps([{"id": c.id, "code": c.code[language]} for c in cases])
    completed = subprocess.run(
        command, input=payload.encode("utf-8"), capture_output=True, env=env, timeout=300
    )
    if completed.returncode != 0:
        raise SystemExit(
            f"The {language} observer failed:\n{completed.stderr.decode('utf-8', 'replace')}"
        )
    report = json.loads(completed.stdout.decode("ascii"))
    return report["runtime"], {item["id"]: item["result"] for item in report["results"]}


def run_all(categories: list[Category], only: set[str] | None) -> tuple[dict, list[str], int]:
    cases = [c for cat in categories for c in cat.cases
             if not only or c.id in only or cat.name in only]
    runtimes = {}
    failures = []
    for language in OBSERVERS:
        mine = [c for c in cases if language in c.code]
        if not mine:
            continue
        runtime, actual = observe(language, mine)
        runtimes[language] = runtime
        major = runtime["version"].rsplit(".", 1)[0] if language == "python" else runtime["version"].split(".")[0]
        if major != RECORDED_VERSIONS[language]:
            print(f"WARNING: results were recorded with {language} {RECORDED_VERSIONS[language]}, "
                  f"this is {runtime['version']}.")
        for case in mine:
            if actual[case.id] != case.recorded[language]:
                failures.append(
                    f"{case.id} [{language}]\n    recorded: {case.recorded[language]}\n"
                    f"    actual:   {actual[case.id]}"
                )
    return runtimes, failures, len(cases)


# ---------------------------------------------------------------- self-test

# Values each observer must describe differently. If two of these printed the
# same, the catalogue (and a verifier built on the observer) could call two
# different results equal.
LOOK_ALIKES = {
    "python": ["0.0", "-0.0", "0", "False", 'float("nan")', "None", "1", "1.0", "True", "(1,)", "[1]",
               '"\\u00e9"', '"e\\u0301"', '"a"', '"a\\u200b"', '{"a": 1, "b": 2}', '{"b": 2, "a": 1}',
               "{1}", "frozenset({1})", "{1: 1}", '{"1": 1}', 'b"a"', "2**53 + 1", "2**53"],
    "javascript": ["0", "-0", "NaN", "undefined", "null", "[, 1]", "[undefined, 1]", "[null, 1]",
                   'new Map([["a", 1]])', "({a: 1})", "1n", "1", '"1"', "true", '"\\u00e9"', '"e\\u0301"',
                   '"a"', '"a\\u200b"', "({a: 1, b: 2})", "({b: 2, a: 1})", "({})", "({a: undefined})",
                   "Object.create(null)", "new Set([1])", "[1]", "2**53 + 1", "2**53 + 2"],
}


def self_test(categories: list[Category]) -> list[str]:
    """Prove the runner can fail: look-alike values print differently, and
    corrupted records are reported."""
    problems = []
    for language, snippets in LOOK_ALIKES.items():
        fake = [Case("self", {"id": f"self.{i}"}, {language: code}, {language: ""})
                for i, code in enumerate(snippets)]
        _, actual = observe(language, fake)
        seen: dict[str, str] = {}
        for case in fake:
            text = actual[case.id]
            if text in seen:
                problems.append(f"{language} observer prints {seen[text]} and {case.code[language]} "
                                f"alike: {text}")
            seen[text] = case.code[language]
    by_id = {c.id: c for cat in categories for c in cat.cases}
    mutations = [("numbers.modulo-negative-zero", "javascript", "number 0"),
                 ("numbers.true-division-whole", "python", "int 2"),
                 ("typescript.cast-is-not-conversion", "typescript", "number 5")]
    mutations = [m for m in mutations if m[0] in by_id]
    for case_id, language, wrong in mutations:
        case = by_id[case_id]
        mutated = Case(case.category, case.data, case.code, dict(case.recorded, **{language: wrong}))
        _, failures, _ = run_all([Category("self", "", "", [mutated])], None)
        if not any(f.startswith(f"{case_id} [{language}]") for f in failures):
            problems.append(f"a corrupted record of {case_id} [{language}] was not caught")
    return problems


# ---------------------------------------------------------------- documents

def result_md(result: str) -> str:
    if "`" in result:
        return f"``{result}``"
    return f"`{result}`"


def runtime_line(runtimes: dict) -> str:
    py = runtimes.get("python", {})
    js = runtimes.get("javascript", {})
    return (f"Python {py.get('version', '?').rsplit('.', 1)[0]} (Unicode {py.get('unicode', '?')}) and "
            f"Node.js {js.get('version', '?').split('.')[0]} (Unicode {js.get('unicode', '?')})")


def category_page(category: Category, runtimes: dict) -> str:
    lines = [
        f"# {category.title}",
        "",
        "<!-- Generated by evaluation/semantics/run_probes.py --write-docs. Edit the cases, not this page. -->",
        "",
        category.intro.strip(),
        "",
        f"Every result below was produced by {runtime_line(runtimes)} and is re-checked by the probe "
        "runner. Results are written as `<type> <exact form>`: Python shows `type(x).__name__` and "
        "`ascii(repr(x))`, JavaScript shows `typeof x` and `util.inspect(x)`, with non-ASCII "
        "characters escaped.",
        "",
        "| Id | Trap | Severity |",
        "| --- | --- | --- |",
    ]
    for case in category.cases:
        anchor = case.id.replace(".", "")
        title = case.data["title"].replace("|", "\\|")
        lines.append(f"| [`{case.id}`](#{anchor}) | {title} | {case.data['severity']} |")
    for case in category.cases:
        d = case.data
        lines += ["", f"## {case.id}", "", f"**{d['title']}**", "", f"Input: {d['input']}", ""]
        for language in case.code:
            lines += [f"{OBSERVERS[language][0]}:", "", f"```{language}",
                      case.code[language].strip("\n"), "```", "",
                      f"gives {result_md(case.recorded[language])}", ""]
        lines += [
            "",
            f"Why: {d['why'].strip()}",
            "",
            f"Translation trap: {d['ai_trap'].strip()}",
            "",
            f"Severity: {d['severity']}. Contract: `{d['contract']}` ({CONTRACT_RULES[d['contract']]})"
            + (f" {d['contract_note'].strip()}" if d.get("contract_note") else ""),
            "",
            "Sources: " + ", ".join(f"<{url}>" for url in d["sources"]),
        ]
        if d.get("found_by"):
            lines += ["", f"Found by: {d['found_by']} (independent second researcher; result re-run here)."]
    return "\n".join(lines).rstrip() + "\n"


def index_page(categories: list[Category], runtimes: dict) -> str:
    total = sum(len(c.cases) for c in categories)
    by_severity = {s: sum(1 for c in categories for k in c.cases if k.data["severity"] == s) for s in SEVERITIES}
    lines = [
        "# Semantic differences between languages",
        "",
        "<!-- Generated by evaluation/semantics/run_probes.py --write-docs. Edit the cases, not this page. -->",
        "",
        "An executable catalogue of places where a faithful-looking translation between languages "
        "changes behaviour, or where a cross-language value comparison can lie. It is the reference "
        "for the rules of `omnic verify` (see [STRATEGY.md](../STRATEGY.md)).",
        "",
        f"**{total} cases** ({by_severity['high']} high, {by_severity['medium']} medium, "
        f"{by_severity['low']} low severity), each run in {runtime_line(runtimes)}. "
        "The cases are data in [evaluation/semantics/cases](../../evaluation/semantics/cases); "
        "`python dev.py semantics` runs every case in both runtimes and fails if any recorded result "
        "differs from what the runtimes do, or if these pages are out of date.",
        "",
        "Start with [the 30 most dangerous traps](TOP-30.md). How the structure extends to Rust, Go, "
        "C/C++, Java and C#: [EXTENDING.md](EXTENDING.md).",
        "",
        "No catalogue removes every failure. What this one guarantees is narrower: every result "
        "written here is what the named runtimes really do.",
        "",
        "## Categories",
        "",
        "| Category | Cases | High |",
        "| --- | --- | --- |",
    ]
    for cat in categories:
        high = sum(1 for k in cat.cases if k.data["severity"] == "high")
        lines.append(f"| [{cat.title}]({cat.name}.md) | {len(cat.cases)} | {high} |")
    lines += [
        "",
        "## Equivalence contract rules",
        "",
        "Each case names how a verifier's equivalence contract should treat it. Strict is the "
        "default: two results are equal only when they have the same kind and exactly the same "
        "value. `real_difference` cases are always reported. Every other rule is an explicit "
        "opt-out a user writes into the contract; without it the difference is reported.",
        "",
        "| Rule | Meaning | Cases |",
        "| --- | --- | --- |",
    ]
    for rule, meaning in CONTRACT_RULES.items():
        count = sum(1 for c in categories for k in c.cases if k.data["contract"] == rule)
        lines.append(f"| `{rule}` | {meaning} | {count} |")
    lines += [
        "",
        "## Severity",
        "",
        "- **high**: a natural translation silently gives a wrong result on ordinary inputs, or a "
        "common comparator hides a real difference.",
        "- **medium**: wrong on less common but realistic inputs (edge values, non-ASCII text).",
        "- **low**: rare inputs, or the difference is loud (an error) rather than silent.",
    ]
    return "\n".join(lines).rstrip() + "\n"


def top30_page(categories: list[Category], runtimes: dict) -> str:
    """The ranked list in top30.toml, with each case's recorded results."""
    with open(HERE / "top30.toml", "rb") as handle:
        traps = tomllib.load(handle)["trap"]
    cases = {k.id: (cat, k) for cat in categories for k in cat.cases}
    ids = [t["id"] for t in traps]
    if len(ids) != 30 or len(set(ids)) != 30:
        raise SystemExit(f"top30.toml must list 30 different cases, it lists {len(set(ids))}.")
    missing = [i for i in ids if i not in cases]
    if missing:
        raise SystemExit("top30.toml names cases that do not exist: " + ", ".join(missing))
    lines = [
        "# The 30 most dangerous traps",
        "",
        "<!-- Generated by evaluation/semantics/run_probes.py --write-docs from evaluation/semantics/top30.toml. -->",
        "",
        "Chosen because the translation looks correct, the translated code runs without an error, the wrong value appears "
        "on ordinary inputs, and the pattern is written by habit (by people and by AI). Results "
        f"come from {runtime_line(runtimes)}; follow the id for the code, the reason and the sources.",
        "",
        "| # | Case | What goes wrong | Python gives | JavaScript / TypeScript gives |",
        "| --- | --- | --- | --- | --- |",
    ]
    for rank, trap in enumerate(traps, 1):
        cat, case = cases[trap["id"]]
        other = case.recorded.get("javascript", case.recorded.get("typescript", ""))
        cell = lambda r: result_md(r).replace("|", "\\|")
        danger = trap["danger"].strip().replace("|", "\\|")
        anchor = case.id.replace(".", "")
        lines.append(
            f"| {rank} | [`{case.id}`]({cat.name}.md#{anchor}) | "
            f"{danger} | {cell(case.recorded['python'])} | {cell(other)} |"
        )
    return "\n".join(lines).rstrip() + "\n"


def expected_docs(categories: list[Category], runtimes: dict) -> dict[Path, str]:
    pages = {DOCS / "README.md": index_page(categories, runtimes),
             DOCS / "TOP-30.md": top30_page(categories, runtimes)}
    for cat in categories:
        pages[DOCS / f"{cat.name}.md"] = category_page(cat, runtimes)
    return pages


# ---------------------------------------------------------------- sources

def check_sources(categories: list[Category]) -> int:
    by_page: dict[str, set[str]] = {}
    for cat in categories:
        for case in cat.cases:
            for url in case.data["sources"]:
                page, _, anchor = url.partition("#")
                by_page.setdefault(page, set()).add(anchor)
    bad = 0
    for page, anchors in sorted(by_page.items()):
        request = urllib.request.Request(page, headers={"User-Agent": "semantics-catalogue-link-check"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                html = response.read().decode("utf-8", "replace")
        except Exception as error:  # noqa: BLE001
            print(f"FAIL {page}: {error}")
            bad += 1
            continue
        for anchor in sorted(a for a in anchors if a):
            if not re.search(r'(?:id|name)\s*=\s*["\']?' + re.escape(anchor) + r'["\'\s>]', html):
                print(f"FAIL {page}#{anchor}: anchor not found")
                bad += 1
        print(f"ok   {page} ({len([a for a in anchors if a])} anchors)")
    print(f"{len(by_page)} pages, {bad} problems")
    return 1 if bad else 0


# ---------------------------------------------------------------- omnic verify

def verify_cases(categories: list[Category], only: set[str] | None) -> int:
    """Hold `omnic verify`'s comparison to the catalogue.

    For every case: a real difference must be reported under the strict
    default; an opt-out case must be reported under strict AND count as equal
    once its own rule is switched on. A case whose values cannot be observed
    faithfully is listed, never counted as passing. float_tolerance cases are
    checked with a relative tolerance of 1e-6 (single precision) and
    error_kinds_mapped cases with "any error equals any error".
    """
    import tempfile
    from omnic.adapters.verify_observers import observer_for
    from omnic.verify.contract import Contract, Rules
    from omnic.verify.observer import Observer
    from omnic.verify.run import compare_calls

    folder = Path(tempfile.mkdtemp(prefix="omnic-semantics-"))
    observers = {}
    try:
        for language, name in (("python", "empty.py"), ("javascript", "empty.mjs")):
            (folder / name).write_text("", encoding="utf-8")
            command = observer_for(folder / name)
            observers[language] = Observer(command.argv, command.env, folder / name)
            observers[language].start()
        wrong, unobserved, checked = [], [], 0
        for cat in categories:
            for case in cat.cases:
                if only and case.id not in only and cat.name not in only:
                    continue
                other = "typescript" if "typescript" in case.code else "javascript"
                if "python" not in case.code or other not in case.code:
                    continue
                left = observers["python"].request({"op": "eval", "code": case.code["python"]}, 30)
                right = observers["javascript"].request(
                    {"op": "eval", "code": case.code[other], "typescript": other == "typescript"}, 30)
                if "failure" in left or "failure" in right:
                    wrong.append(f"{case.id}: observer failed: {left.get('failure') or right.get('failure')}")
                    continue
                rule = case.data["contract"]
                strict = compare_calls(left, right, Rules())
                if strict.unknown and not strict.differences:
                    unobserved.append(f"{case.id}: cannot be observed faithfully at {', '.join(strict.unknown)}")
                    continue
                checked += 1
                if rule == "text_form_ignored":
                    if strict.differences:
                        wrong.append(f"{case.id}: only the text form differs, but strict reports "
                                     f"{strict.differences[0].reason} at {strict.differences[0].path}")
                    continue
                if not strict.differences:
                    wrong.append(f"{case.id}: strict comparison calls the results equal "
                                 f"(contract {rule}): a difference would be hidden")
                    continue
                if rule == "real_difference":
                    continue
                opt_out = Contract.from_data({
                    "rules": [rule] if rule not in ("float_tolerance", "error_kinds_mapped") else [],
                    **({"float_tolerance": {"absolute": 1e-9, "relative": 1e-6}} if rule == "float_tolerance" else {}),
                    **({"error_kinds": {"*": "*"}} if rule == "error_kinds_mapped" else {}),
                }).base
                relaxed = compare_calls(left, right, opt_out)
                if relaxed.differences:
                    wrong.append(f"{case.id}: still different with {rule} switched on: "
                                 f"{relaxed.differences[0].reason} at {relaxed.differences[0].path}")
    finally:
        for observer in observers.values():
            observer.close()
        shutil.rmtree(folder, ignore_errors=True)
    for line in wrong:
        print("WRONG " + line)
    for line in unobserved:
        print("UNOBSERVED " + line)
    print(f"omnic verify against the catalogue: {checked} cases checked, {len(wrong)} wrong, "
          f"{len(unobserved)} could not be observed faithfully.")
    return 1 if wrong else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", nargs="*", help="case ids or category names to run")
    parser.add_argument("--write-docs", action="store_true", help="regenerate docs/semantics")
    parser.add_argument("--check-sources", action="store_true", help="fetch every cited page")
    parser.add_argument("--verify", action="store_true",
                        help="run every case through omnic verify's observers and comparison rules")
    args = parser.parse_args()
    categories = load()
    if args.verify:
        return verify_cases(categories, set(args.only) if args.only else None)
    if args.check_sources:
        return check_sources(categories)
    only = set(args.only) if args.only else None
    if only:
        known = {c.id for cat in categories for c in cat.cases} | {cat.name for cat in categories}
        unknown = sorted(only - known)
        if unknown:
            print("No case or category named: " + ", ".join(unknown))
            return 2
    runtimes, failures, count = run_all(categories, only)
    for failure in failures:
        print("MISMATCH " + failure)
    if failures:
        print(f"{len(failures)} recorded results differ from the runtimes ({count} cases run).")
        return 1
    print(f"{count} cases: every recorded result matches {runtime_line(runtimes)}.")
    if only:
        return 0
    problems = self_test(categories)
    for problem in problems:
        print("SELF-TEST FAILED: " + problem)
    if problems:
        return 1
    print("Self-test: look-alike values print differently and corrupted records are caught.")
    pages = expected_docs(categories, runtimes)
    if args.write_docs:
        DOCS.mkdir(parents=True, exist_ok=True)
        for path, text in pages.items():
            path.write_text(text, encoding="utf-8", newline="\n")
        print(f"Wrote {len(pages)} pages to docs/semantics.")
        return 0
    stale = [p for p, text in pages.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    if stale:
        print("docs/semantics is out of date (run with --write-docs): "
              + ", ".join(p.name for p in stale))
        return 1
    print("docs/semantics matches the cases.")
    return verify_cases(categories, None)


if __name__ == "__main__":
    raise SystemExit(main())
