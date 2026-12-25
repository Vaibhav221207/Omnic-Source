"""External verifier cases resolve beside the manifest and validate before work."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.helpers import SRC  # places src on sys.path
from omnic.errors import UsageError
from omnic.verify_manifest import load_manifest


class ManifestCaseFileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.manifest = self.root / "suite.json"
        self.group = {"id": "one", "left": "left.py", "right": "right.js"}
        self.rows = [{"id": "two", "function": "double", "args": [2]}]

    def write_manifest(self, groups):
        self.manifest.write_text(json.dumps({"groups": groups}), encoding="utf-8")

    def test_reference_matches_inline_and_collects_inputs(self):
        self.write_manifest([dict(self.group, cases=self.rows)])
        expected = load_manifest(self.manifest)
        data = self.root / "fixtures"
        data.mkdir()
        for name, content in (("cases.json", json.dumps(self.rows)),
                              ("cases.jsonl", json.dumps(self.rows[0]))):
            fixture = data / name
            fixture.write_text(content, encoding="utf-8")
            for ref in (str(fixture.relative_to(self.root)), str(fixture)):
                with self.subTest(ref=ref):
                    self.write_manifest([dict(self.group, cases_file=ref)])
                    self.assertEqual(load_manifest(self.manifest), expected)
                    inputs = [self.manifest]
                    self.assertEqual(load_manifest(self.manifest, case_files=inputs), expected)
                    self.assertEqual(inputs, [self.manifest, fixture.resolve()])

    def test_both_or_neither_case_sources_are_invalid(self):
        for sources in ({}, {"cases": [], "cases_file": "cases.json"}):
            with self.subTest(sources=sources):
                self.write_manifest([dict(self.group, **sources)])
                with self.assertRaisesRegex(UsageError, "group 1"):
                    load_manifest(self.manifest)

    def test_bad_case_path_matches_other_path_rules(self):
        bad = [None, " ", "hi\0there"]
        if Path("C:relative").anchor:
            bad.extend(["C:relative", r"\rooted-on-current-drive"])
        for ref in bad:
            with self.subTest(ref=ref):
                self.write_manifest([dict(self.group, cases_file=ref)])
                with self.assertRaisesRegex(UsageError, "cases_file"):
                    load_manifest(self.manifest)

    def test_later_bad_reference_raises_without_starting_observers_or_collecting_paths(self):
        (self.root / "ok.json").write_text(json.dumps(self.rows), encoding="utf-8")
        (self.root / "invalid.json").write_text("{", encoding="utf-8")
        for invalid in ("missing.json", "invalid.json"):
            with self.subTest(invalid=invalid):
                self.write_manifest([dict(self.group, cases_file="ok.json"),
                                     dict(self.group, id="two", cases_file=invalid)])
                inputs = [self.manifest]
                with patch("subprocess.Popen", side_effect=AssertionError("observer started")):
                    with self.assertRaisesRegex(UsageError, invalid):
                        load_manifest(self.manifest, case_files=inputs)
                self.assertEqual(inputs, [self.manifest])
