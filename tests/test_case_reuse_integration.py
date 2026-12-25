"""Black-box acceptance of portable case files using two real observers and the published CLI."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import run_cli
from omnic.errors import EXIT_DIFFERENT, EXIT_USAGE


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class CaseReuseIntegration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.sources = self.base / "suite with spaces"
        self.sources.mkdir()
        (self.sources / "left.py").write_text(
            "total = 0\n"
            "def bump(n):\n    global total\n    total += n\n    return total\n"
            "def ticket(): return {'total': total, 'valid': True}\n"
            "def debit(n): return total - n\n", encoding="utf-8")
        (self.sources / "right.mjs").write_text(
            "let total=0;\n"
            "export function bump(n) { total += n; return total; }\n"
            "export function ticket() { return {valid:true, total}; }\n"
            "export function debit(n) { return total - n - 1; }\n", encoding="utf-8")
        self.bump = {"id": "seed", "function": "bump", "args": [5]}
        self.ticket = {"id": "order", "function": "ticket", "args": []}
        self.debit = {"id": "-debit", "function": "debit", "args": [1]}

    def command(self, args, expected, *, cwd=None):
        result = run_cli(*map(str, args), cwd=str(cwd or self.base),
                         env={"PYTHONDONTWRITEBYTECODE": "1"})
        self.assertEqual(result.returncode, expected, result.stderr + result.stdout)
        return result

    def verify(self, args, expected=EXIT_DIFFERENT, *, cwd=None):
        return self.command(["verify", *args], expected, cwd=cwd)

    def replay(self, finding):
        program, *argv = finding["replay_argv"]
        self.assertEqual(program, "omnic")
        replayed = json.loads(self.command(argv, EXIT_DIFFERENT, cwd=self.base).stdout)
        self.assertEqual(replayed, {k: v for k, v in finding.items() if k != "replay_argv"})
        return replayed

    def put(self, name, obj):
        path = self.sources / name
        path.write_text(json.dumps(obj), encoding="utf-8")
        return path

    def findings(self, out):
        return json.loads((out / "findings.json").read_text(encoding="utf-8"))

    def test_direct_jsonl_replays_state_and_retains_effective_options(self):
        cases = self.sources / "existing cases.jsonl"
        cases.write_text("\n\n".join(map(json.dumps, ([5], self.ticket, self.debit))) + "\n",
                         encoding="utf-8")
        rules = self.put("ticket rules.json",
                         {"functions": {"ticket": {"rules": ["key_order_ignored"]}}})
        original = cases.read_bytes()
        args = ["left.py", "right.mjs", "--cases", cases.name, "--function", "bump"]
        strict = self.base / "strict"
        self.verify([*args, "--out", strict], cwd=self.sources)
        self.assertEqual([r["id"] for r in self.findings(strict)], ["order", "-debit"])
        out = self.base / "contract"
        self.verify([*args, "--contract", rules.name, "--timeout", "4.5", "--out", out],
                    cwd=self.sources)
        row, = self.findings(out)
        # The fallback call from the bare first row must affect this later result.
        self.assertEqual((row["group"], row["id"], row["left"]["value"], row["right"]["value"]),
                         ("cases", "-debit", 4, 3))
        # Contract and timeout would not otherwise affect this short, scalar target.
        tokens = [piece for arg in row["replay_argv"] for piece in arg.split("=", 1)]
        self.assertIn(str(rules.resolve()), tokens)
        self.assertIn("--contract", tokens)
        self.assertIn("--timeout", tokens)
        self.assertIn("4.5", tokens)
        self.replay(row)
        self.assertEqual(cases.read_bytes(), original)

    def test_referenced_and_inline_manifests_produce_identical_observations(self):
        named = [self.bump, self.debit]
        exports = self.sources / "exports"
        exports.mkdir()
        groups = []
        referenced = []
        for key, seed in (("small", 5), ("large", 12)):
            cases = [dict(named[0], args=[seed]), named[1]]
            headers = {"id": key, "left": "left.py", "right": "right.mjs"}
            case_path = f"exports/{key}.json"
            self.put(case_path, cases)
            groups.append(dict(headers, cases=cases))
            referenced.append(dict(headers, cases_file=case_path))
        rows = []
        for mode, groupspec in (("inline", groups), ("external", referenced)):
            manifest = self.put(f"{mode}.json", {"groups": groupspec})
            out = self.base / mode
            self.verify(["--manifest", manifest, "--out", out])
            findings = self.findings(out)
            rows.append([{k: v for k, v in r.items() if k != "replay_argv"} for r in findings])
            if mode == "external":
                self.assertEqual([(r["group"], r["id"], r["left"]["value"]) for r in findings],
                                 [("small", "-debit", 4), ("large", "-debit", 11)])
                self.replay(findings[1])
        self.assertEqual(rows[0], rows[1])

    def test_manifest_output_never_replaces_external_case_file(self):
        protected = self.put("summary.json", [self.bump, self.debit])
        original = protected.read_bytes()
        manifest = self.put("group.json", {"groups": [
            {"id": "example", "left": "left.py", "right": "right.mjs",
             "cases_file": protected.name}]})
        result = self.verify(["--manifest", manifest, "--out", self.sources], EXIT_USAGE)
        self.assertIn("overwrite", result.stderr.lower())
        self.assertEqual(protected.read_bytes(), original)
        self.assertFalse((self.sources / "findings.json").exists())
        self.assertFalse((self.sources / "report.html").exists())
