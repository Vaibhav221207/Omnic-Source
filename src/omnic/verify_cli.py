"""`omnic verify`: the command-line side of the comparison operation.

The comparison itself is in omnic/verify and knows no language; this module
turns files into observer commands (omnic/adapters/verify_observers.py),
prints results, and runs the built-in self-test.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from omnic.adapters.verify_observers import RuntimeMissing
from omnic.errors import EXIT_DIFFERENT, EXIT_ENVIRONMENT, EXIT_INCOMPLETE, EXIT_OK, UsageError
from omnic.verify import inputs as inputs_mod
from omnic.verify import records
from omnic.verify.compare import show
from omnic.verify.contract import Contract
from omnic.verify.run import Settings, replay, verify, validate_timeout
from omnic.verify_api import side_for

SELFTEST = Path(__file__).resolve().parent / "verify" / "selftest"
TRUST = ("omnic verify runs both files with your own permissions. "
         "It is not a security sandbox: only compare code you trust.")


def add_parser(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "verify", help="compare a Python file with its JavaScript/TypeScript twin on the same inputs",
        description="Runs the same inputs through functions in two files, in the real runtimes, "
        "and reports every input where they behave differently (docs/VERIFY.md). " + TRUST)
    parser.add_argument("left", nargs="?", help="the first file (for example the original Python)")
    parser.add_argument("right", nargs="?", help="the second file (for example the TypeScript port)")
    parser.add_argument("--manifest", metavar="FILE",
                        help="compare ordered groups of named cases from a JSON manifest and write a report")
    parser.add_argument("--cases", metavar="FILE",
                        help="compare existing ordered JSON/JSONL cases for LEFT and RIGHT; "
                        "--function supplies a fallback for rows without a function")
    parser.add_argument("--group", metavar="ID", help="replay a case in this manifest group (with --case)")
    parser.add_argument("--case", metavar="ID", help="replay this case and its earlier calls (--manifest also requires --group)")
    parser.add_argument("--function", action="append", default=[], metavar="NAME[=OTHER]",
                        help="compare only this function; OTHER names its twin if the name differs "
                        "(default: every function both files define, matching snake_case and camelCase)")
    parser.add_argument("--inputs", metavar="FILE", help="JSON Lines file of inputs (see docs/VERIFY.md)")
    parser.add_argument("--generate", type=int, default=0, metavar="N",
                        help="also try N inputs per function made by changing the given ones")
    parser.add_argument("--seed", type=int, default=0, help="seed for --generate (default 0)")
    parser.add_argument("--contract", metavar="FILE", help="JSON contract with explicit opt-outs")
    parser.add_argument("--out", default="omnic-verify", metavar="DIR",
                        help="folder for findings.json, summary.json and report.html (default omnic-verify)")
    parser.add_argument("--timeout", type=float, metavar="SECONDS",
                        help="time limit for one call (default 10)")
    parser.add_argument("--max-shrink", type=int, metavar="N",
                        help="opt in to shrinking with up to N tries per finding (default: off)")
    parser.add_argument("--json", action="store_true", help="print the summary as JSON")
    parser.add_argument("--replay", metavar="FINDINGS", help="re-run one recorded finding")
    parser.add_argument("--finding", metavar="ID", help="the finding to replay (with --replay)")
    parser.add_argument("--self-test", action="store_true",
                        help="prove the comparison catches known differences before trusting it")


def command(args: argparse.Namespace) -> int:
    try:
        if args.timeout is None and (not args.replay or args.self_test):
            args.timeout = 10.0
        if args.timeout is not None:
            validate_timeout(args.timeout, allow_zero=True, where="--timeout")
        if args.manifest is not None or args.cases is not None:
            return _named_cases(args)
        if args.group is not None or args.case is not None:
            raise UsageError("--group requires --manifest; --case requires --manifest or --cases")
        if args.self_test:
            return _self_test(args)
        if args.replay:
            return _replay(args)
        return _verify(args)
    except RuntimeMissing as error:
        print(f"omnic: {error}", file=sys.stderr)
        return EXIT_ENVIRONMENT


def _named_cases(args: argparse.Namespace) -> int:
    """Shared comparison/report and ordered-prefix replay for both case sources."""
    from omnic.verify_api import _StaticManifestGroups, compare_groups, replay_case

    direct = args.cases is not None
    mode = "--cases" if direct else "--manifest"
    if direct and args.manifest is not None:
        raise UsageError("--cases and --manifest are separate input modes; choose one")
    if (args.inputs is not None or args.generate != 0 or args.seed != 0 or args.max_shrink is not None
            or args.replay is not None or args.finding is not None or args.self_test):
        raise UsageError(f"{mode} cannot be combined with --inputs, generation, shrink, "
                         "finding replay, or self-test options")
    if args.case is not None and args.out != "omnic-verify":
        raise UsageError("case replay prints the case as JSON; do not supply --out")

    protected: list[Path] = []
    replay_base = None
    if direct:
        if not args.left or not args.right:
            raise UsageError("give two files: omnic verify LEFT RIGHT --cases FILE")
        if args.group is not None:
            raise UsageError("--cases replays with --case ID alone, not --group")
        if len(args.function) > 1:
            raise UsageError("--cases accepts at most one --function fallback")
        from omnic.verify_case_file import load_cases

        primary = Path(args.cases).resolve()
        left, right = Path(args.left).resolve(), Path(args.right).resolve()
        default_function = args.function[0] if args.function else None
        cases = load_cases(primary, default_function=default_function)
        group_id = "cases"
        groups = _StaticManifestGroups([dict(id=group_id, left=left, right=right, cases=cases)])
        replay_base = (str(left), str(right), f"--cases={primary}")
        if default_function is not None:
            replay_base += (f"--function={default_function}",)
        protected.extend((left, right))
    else:
        if args.left is not None or args.right is not None or args.function:
            raise UsageError("--manifest cannot be combined with two-file or --function options")
        if (args.group is None) != (args.case is None):
            raise UsageError("manifest replay requires both --group ID and --case ID")
        from omnic.verify_manifest import load_manifest

        primary = Path(args.manifest).resolve()
        groups = _StaticManifestGroups(load_manifest(primary, case_files=protected))
        group_id = args.group
    contract = None
    replay_flags = []
    if args.contract is not None:
        path = Path(args.contract).resolve()
        protected.append(path)
        try:
            contract = Contract.from_file(path).source
        except UnicodeError as error:
            raise UsageError(f"contract {path} is not UTF-8: {error}") from None
        replay_flags.append(f"--contract={path}")
    if args.timeout != 10.0:
        replay_flags.append(f"--timeout={args.timeout}")

    if args.case is not None:
        row = replay_case(groups, group_id, args.case, contract=contract, timeout=args.timeout)
        print(json.dumps(row, ensure_ascii=True))
        outcome = row["status"]
    else:
        from omnic.verify_manifest_report import write_report

        rows = compare_groups(groups, contract=contract, timeout=args.timeout)
        summary = {}
        files = write_report(Path(args.out), rows, primary, replay_base=replay_base,
                             replay_flags=tuple(replay_flags), protected_inputs=tuple(protected),
                             summary_out=summary)
        outcome = summary["outcome"]
        if args.json:
            print(json.dumps({**summary, "files": {k: str(v) for k, v in files.items()}},
                             ensure_ascii=True, indent=1))
        else:
            print(f"{summary['cases']} cases; {summary['findings']} difference(s); "
                  f"{summary['incomplete']} incomplete.\nReport: {files['report']}")
    return {"same": EXIT_OK, "different": EXIT_DIFFERENT, "incomplete": EXIT_INCOMPLETE}[outcome]


def _verify(args: argparse.Namespace) -> int:
    if not args.left or not args.right:
        raise UsageError("give two files: omnic verify LEFT RIGHT --inputs FILE")
    if not args.inputs:
        raise UsageError("give inputs with --inputs FILE (JSON Lines; see docs/VERIFY.md)")
    max_shrink = args.max_shrink or 0
    if args.generate < 0 or max_shrink < 0:
        raise UsageError("--generate and --max-shrink take 0 or more")
    left, right = side_for(args.left), side_for(args.right)
    contract = Contract.from_file(Path(args.contract)) if args.contract else Contract.strict()
    given = inputs_mod.load(Path(args.inputs))
    settings = Settings(args.function, args.generate, args.seed, args.timeout, max_shrink)
    result = verify(left, right, given, contract, settings)
    files = records.write(Path(args.out), result.summary, result.findings, args.out,
                          history=result.history, timeout=args.timeout)
    if args.json:
        print(json.dumps({**result.summary, "files": {k: str(v) for k, v in files.items()}},
                         ensure_ascii=True, indent=1))
    else:
        _print_text(result.summary, result.findings, files)
    return result.exit_code


def _print_text(summary: dict, findings: list[dict], files: dict) -> None:
    counts = summary["inputs"]
    left, right = summary["left"], summary["right"]
    print(f"{Path(left['file']).name} ({left['language']}) vs {Path(right['file']).name} ({right['language']})")
    print(f"{counts['run']} inputs compared ({counts['given']} given, {counts['generated']} generated) "
          f"across {len(summary['pairs'])} function(s).")
    for name in summary["only_left"]:
        print(f"  not compared: {name} exists only on the left")
    for name in summary["only_right"]:
        print(f"  not compared: {name} exists only on the right")
    shown_symptoms: dict[str, int] = {}
    for finding in findings:
        shown_symptoms[finding["symptom"]] = shown_symptoms.get(finding["symptom"], 0) + 1
        if shown_symptoms[finding["symptom"]] > 3:
            continue  # the rest are in findings.json and report.html
        first = finding["differences"][0]
        print(f"\n{finding['id']} {finding['function']['left']}: input {json.dumps(finding['input'], ensure_ascii=False)}")
        print(f"   left:  {show(finding['left']['result'])}")
        print(f"   right: {show(finding['right']['result'])}")
        print(f"   at {first['path']}: {first['reason']} ({first['left']} vs {first['right']})")
        print(f"   replay: {finding['replay']}")
    for symptom, count in shown_symptoms.items():
        if count > 3:
            print(f"\n... {count - 3} more findings with the symptom \"{symptom}\" "
                  "(each a different input; see the report)")
    if summary["incomplete"]:
        print(f"\nIncomplete ({len(summary['incomplete'])}):")
        for item in summary["incomplete"][:20]:
            shown = f" input {json.dumps(item['input'], ensure_ascii=False)}" if item.get("input") is not None else ""
            print(f"  {item['function']}: {item['reason']}{shown}")
        if len(summary["incomplete"]) > 20:
            print(f"  ... {len(summary['incomplete']) - 20} more in summary.json")
    verdict = {
        "different": f"DIFFERENT: {summary['findings']} finding(s).",
        "same": "NO DIFFERENCE in the inputs tried (evidence for these inputs, not proof for all).",
        "incomplete": "INCOMPLETE: nothing different was found, but not everything could be compared.",
    }[summary["outcome"]]
    print(f"\n{verdict}\nReport: {files['report']}")


def _replay(args: argparse.Namespace) -> int:
    if not args.finding:
        raise UsageError("give the finding to replay: --finding ID")
    record = records.read_findings(Path(args.replay))
    found = [f for f in record.get("findings", []) if f["id"] == args.finding]
    if not found:
        raise UsageError(f"no finding {args.finding} in {args.replay}")
    left, right = side_for(record["left"]["file"]), side_for(record["right"]["file"])
    contract = Contract.from_data(record.get("contract") or {}, args.replay)
    if record["format"] == records.FORMAT and (
            not isinstance(record.get("history"), list) or "history_count" not in found[0]):
        raise UsageError("missing call history in findings")
    timeout = args.timeout if args.timeout is not None else record.get("timeout", 10.0)
    validate_timeout(timeout, allow_zero=True, where="timeout in findings")
    code, result = replay(left, right, found[0], contract, timeout, history=record.get("history"))
    if result.kind == "different":
        first = result.outcome.differences[0]
        print(f"{args.finding}: still different at {first.path}: {first.reason} "
              f"({first.left} vs {first.right})")
    elif result.kind == "same":
        print(f"{args.finding}: no difference any more.")
    else:
        print(f"{args.finding}: incomplete: {result.reason}")
    return code


def _self_test(args: argparse.Namespace) -> int:
    """Run the built-in pairs: every known difference must be found, every control must pass."""
    expected = json.loads((SELFTEST / "expected.json").read_text(encoding="utf-8"))
    given = inputs_mod.load(SELFTEST / "inputs.jsonl")
    problems = []
    for right_name in ("pair.mjs", "pair.ts"):
        left, right = side_for(SELFTEST / "pair.py"), side_for(SELFTEST / right_name)
        result = verify(left, right, given, Contract.strict(), Settings(timeout=args.timeout))
        found = {f["function"]["left"] for f in result.findings}
        incomplete = {i["function"] for i in result.summary["incomplete"]}
        for name in expected["different"]:
            if name not in found:
                problems.append(f"{right_name}: missed the known difference in {name}")
        for name in expected["same"]:
            if name in found:
                problems.append(f"{right_name}: false alarm on the matching control {name}")
        for name in expected["incomplete"]:
            if name not in incomplete or name in found:
                problems.append(f"{right_name}: {name} should be reported as incomplete")
        for name in incomplete - set(expected["incomplete"]):
            problems.append(f"{right_name}: unexpected incomplete result for {name}")
    for problem in problems:
        print(f"SELF-TEST FAILED: {problem}")
    if problems:
        return EXIT_DIFFERENT
    total = len(expected["different"]) + len(expected["same"]) + len(expected["incomplete"])
    print(f"Self-test passed: {len(expected['different'])} known differences found, "
          f"{len(expected['same'])} matching controls passed, {len(expected['incomplete'])} "
          f"incomplete cases reported ({total} functions, JavaScript and TypeScript).")
    return EXIT_OK
