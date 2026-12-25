"""Manifest mode replaces a user-written compare, report and replay driver."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import SRC  # noqa: F401
from omnic.cli import main
from omnic.errors import EXIT_DIFFERENT, EXIT_INCOMPLETE, EXIT_OK, EXIT_USAGE


def command(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(["verify", *map(str, args)])
    return code, out.getvalue(), err.getvalue()


class ManifestCLI(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.manifest = self.base / "cases.json"
        self.out = self.base / "report"
        (self.base / "left.py").write_text("def sample(n): return n\n", encoding="utf-8")
        (self.base / "right.mjs").write_text("export function sample(n) { return n+1; }\n", encoding="utf-8")

    def save(self, cases):
        self.manifest.write_text(json.dumps({"groups": [
            {"id": "-example", "left": "left.py", "right": "right.mjs", "cases": cases}
        ]}), encoding="utf-8")

    def test_zero_driver_comparison_and_replay(self):
        self.save([{"id": "-id", "function": "sample", "args": [0]}])
        code, output, errors = command("--manifest", self.manifest, "--out", self.out, "--json")
        self.assertEqual((code, errors), (EXIT_DIFFERENT, ""))
        self.assertEqual(json.loads(output)["outcome"], "different")
        self.assertTrue((self.out / "report.html").is_file())
        self.assertTrue((self.out / "findings.json").is_file())
        code, output, errors = command("--manifest", self.manifest, "--group=-example", "--case=-id")
        self.assertEqual((code, errors), (EXIT_DIFFERENT, ""))
        self.assertEqual(json.loads(output)["group"], "-example")
        self.assertEqual(json.loads(output)["left"]["value"], 0)

    def test_unobserved_result_is_incomplete(self):
        (self.base / "left.py").write_text("def sample(n): return lambda: n\n", encoding="utf-8")
        (self.base / "right.mjs").write_text("export function sample(n) { return () => n; }\n", encoding="utf-8")
        self.save([{"id": "large", "function": "sample", "args": [1]}])
        for extra in (("--json","--out",self.out), ("--group=-example", "--case=large")):
            code, out, err = command("--manifest", self.manifest, *extra)
            self.assertEqual((code, err), (EXIT_INCOMPLETE, ""))
            self.assertEqual(json.loads(out).get("status", json.loads(out).get("outcome")), "incomplete")

    def test_empty_manifest_is_valid(self):
        self.save([])
        code, output, errors = command("--manifest", self.manifest, "--out", self.out, "--json")
        self.assertEqual((code, errors), (EXIT_OK,""))
        self.assertEqual(json.loads(output)["outcome"], "same")

    def test_conflicting_modes_fail_before_file_loading(self):
        for bad in (("--inputs", "other"), ("left.py",), ("--self-test",), ("--generate", "1"),
                    ("--seed", "1"), ("--max-shrink", "3"), ("--finding", "x"),
                    ("--replay", "other"), ("--function", "sample"),
                    ("--group", "x"), ("--case", "x")):
            with self.subTest(bad=bad):
                code, _, err = command("--manifest", self.manifest, *bad)
                self.assertEqual(code, EXIT_USAGE)
                self.assertNotIn("does not exist", err)
        self.assertEqual(command("--group", "one", "--case", "two")[0], EXIT_USAGE)
