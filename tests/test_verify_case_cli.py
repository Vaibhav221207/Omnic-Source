"""Direct data-file reports, replay commands and option isolation."""
import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import run_cli
from tests.test_verify_manifest_cli import command
from omnic.errors import EXIT_DIFFERENT, EXIT_INCOMPLETE, EXIT_OK, EXIT_USAGE


class CasesCLI(unittest.TestCase):
    def test_conflicts_rejected_before_opening_files(self):
        for opts in (("--inputs", "x"), ("--manifest", "x"), ("--replay", "x"),
                     ("--finding", "x"), ("--self-test",), ("--generate", "1"),
                     ("--seed", "1"), ("--max-shrink", "1"), ("--group", "cases"),
                     ("--function", "a", "--function", "b"), ("--case", "x", "--out", "z")):
            with self.subTest(opts=opts):
                code, _, err = command("missing.py", "missing.mjs", "--cases", "missing.json", *opts)
                self.assertEqual(code, EXIT_USAGE)
                self.assertNotIn("cannot read", err)
        self.assertEqual(command("--cases", "missing.json")[0], EXIT_USAGE)
        self.assertEqual(command("missing.py", "--cases", "missing.json")[0], EXIT_USAGE)

    def test_real_process_writes_reusable_argv_and_replays_ordered_prefix(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            left, right = root / "left.py", root / "right.mjs"
            cases, contract, out = root / "existing data.jsonl", root / "contract.json", root / "out"
            left.write_text("n = 0\ndef step(x):\n    global n\n    n += x\n    return n\n", encoding="utf-8")
            right.write_text("let n=0; export function step(x){n+=x;return n+(n>1?1:0);}", encoding="utf-8")
            cases.write_text('[1]\n{"id":"-second","args":[1]}\n', encoding="utf-8")
            contract.write_text("{}", encoding="utf-8")
            result = run_cli("verify", str(left), str(right), "--cases", str(cases), "--function", "step",
                             "--contract", str(contract), "--timeout", "7", "--out", str(out), "--json")
            self.assertEqual(result.returncode, EXIT_DIFFERENT, result.stderr)
            self.assertEqual((json.loads(result.stdout)["cases"], json.loads(result.stdout)["findings"]), (2, 1))
            finding, = json.loads((out / "findings.json").read_text(encoding="utf-8"))
            self.assertEqual((finding["group"], finding["id"]), ("cases", "-second"))
            argv = finding["replay_argv"]
            # Replay paths are canonical; Windows temp directories may use 8.3 aliases.
            for arg in (str(left.resolve()), str(right.resolve()), "--cases=" + str(cases.resolve()), "--function=step",
                        "--contract=" + str(contract.resolve()), "--timeout=7.0", "--case=-second"):
                self.assertIn(arg, argv)
            self.assertFalse(any(arg.startswith("--group") for arg in argv))
            replay = run_cli(*argv[1:])
            self.assertEqual(replay.returncode, EXIT_DIFFERENT, replay.stderr)
            self.assertEqual(json.loads(replay.stdout), {k: v for k, v in finding.items() if k != "replay_argv"})

    def test_same_and_incomplete_and_no_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            left, right, cases = root / "l.py", root / "r.mjs", root / "rows.json"
            left.write_text("def eq(): return 1\ndef opaque(): return lambda: 1\n", encoding="utf-8")
            right.write_text("export function eq(){return 1} export function opaque(){return ()=>1}", encoding="utf-8")
            for name, expected, code in (("eq", "same", EXIT_OK), ("opaque", "incomplete", EXIT_INCOMPLETE)):
                cases.write_text(json.dumps([{"function": name, "args": []}]), encoding="utf-8")
                result = run_cli("verify", str(left), str(right), "--cases", str(cases), "--case=case-1")
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], expected)
