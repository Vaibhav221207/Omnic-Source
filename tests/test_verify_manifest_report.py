"""The built-in manifest report needs no user-authored renderer."""
import json
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

from omnic.errors import UsageError
from omnic.verify_manifest_report import write_report


class Table(HTMLParser):
    def __init__(self):
        super().__init__()
        self.keys, self.visible, self.scripts = [], [], []
    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr" and "data-group" in attrs:
            self.keys.append((attrs["data-group"], attrs["data-case"]))
        if tag == "script":
            self.scripts.append(attrs)
    def handle_data(self, data):
        self.visible.append(data)


def row(group, case, status, unknown=()):
    return dict(group=group, id=case, function="step", args=[8], status=status,
                left={"value": 8}, right={"value": 9 if status == "different" else 8},
                differences=[{"path": "$", "reason": "different number"}] if status == "different" else [],
                incomplete=list(unknown))


class ManifestReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = self.root / "input file.json"
        self.manifest.write_text("{}", encoding="utf-8")

    def test_zero_driver_reports_order_group_identity_partial_evidence_and_escaping(self):
        strange = """&'"><script>hi</script>"""
        inputs = [row("east", "dup", "same"), row("west", "dup", "different"),
                  row(strange, "dup", "different", ["also unknown"]),
                  row("west", "missing", "incomplete", ["no observation"])]
        before = json.dumps(inputs)
        flags = ("--contract=" + str(self.root / "rules.json"), "--timeout=3.5")
        immediate = {}
        paths = write_report(self.root / "out", inputs, self.manifest, replay_flags=flags, summary_out=immediate)
        self.assertEqual(set(paths), {"findings", "summary", "report"})
        findings = json.loads(paths["findings"].read_text(encoding="utf-8"))
        self.assertEqual([(r["group"], r["id"]) for r in findings], [("west", "dup"), (strange, "dup")])
        for report, original in zip(findings, inputs[1:3]):
            for key, value in original.items():
                self.assertEqual(report[key], value)
            self.assertEqual(report["replay_argv"], ["omnic", "verify", "--manifest=" + str(self.manifest.resolve()),
                             "--group=" + original["group"], "--case=dup", *flags])
        summary = json.loads(paths["summary"].read_text(encoding="utf-8"))
        self.assertEqual(immediate, summary)
        self.assertEqual((summary["outcome"], summary["cases"], summary["findings"], summary["incomplete"]),
                         ("different", 4, 2, 2))
        self.assertEqual([r["incomplete"] for r in summary["incomplete_rows"]],
                         [["also unknown"], ["no observation"]])
        page = Table()
        page.feed(paths["report"].read_text(encoding="utf-8"))
        self.assertEqual(page.keys, [("west", "dup"), (strange, "dup"), ("west", "missing")])
        self.assertEqual(page.scripts, [])
        text = " ".join(page.visible)
        for expected in ("also unknown", "no observation", strange, "different number", '"value": 9', "omnic"):
            self.assertIn(expected, text)
        self.assertEqual(json.dumps(inputs), before)

    def test_no_false_success_or_reported_difference_for_unobserved(self):
        for rows, outcome in [([], "same"), ([row("a", "b", "same")], "same"),
                              ([row("a", "b", "incomplete", ["no worker"])], "incomplete")]:
            paths = write_report(self.root / "out", rows, self.manifest)
            self.assertEqual(json.loads(paths["summary"].read_text())["outcome"], outcome)
            self.assertEqual(json.loads(paths["findings"].read_text()), [])

    def test_does_not_overwrite_input_or_follow_output_alias(self):
        target = self.root / "summary.json"
        target.write_text("owned", encoding="utf-8")
        with self.assertRaises(UsageError):
            write_report(self.root, [], target)
        self.assertEqual(target.read_text(), "owned")
        self.assertFalse((self.root / "findings.json").exists())

    def test_direct_replay_argv_names_only_one_case_and_preserves_flags(self):
        base = (str(self.root / "left file.py"), str(self.root / "right file.js"),
                "--cases=" + str(self.manifest), "--function=step")
        flags = ("--timeout=7", "--contract=" + str(self.root / "rules file.json"))
        key = "O'Brien & Co"
        item = row("default", key, "different", ["unknown"])
        paths = write_report(self.root / "out", [item], self.manifest,
                             replay_base=base, replay_flags=flags)
        expected = ["omnic", "verify", *base, "--case=" + key, *flags]
        findings = json.loads(paths["findings"].read_text(encoding="utf-8"))
        summary = json.loads(paths["summary"].read_text(encoding="utf-8"))
        self.assertEqual(findings[0]["replay_argv"], expected)
        self.assertEqual(summary["incomplete_rows"][0]["replay_argv"], expected)
        page = Table()
        page.feed(paths["report"].read_text(encoding="utf-8"))
        self.assertIn("omnic verify", " ".join(page.visible))
        self.assertNotIn("--group=", " ".join(page.visible))

    def test_refuses_to_replace_primary_direct_cases_file(self):
        cases = self.root / "findings.json"
        cases.write_text("original cases", encoding="utf-8")
        with self.assertRaisesRegex(UsageError, "overwrite"):
            write_report(self.root, [], cases, replay_base=("--cases=" + str(cases),))
        self.assertEqual(cases.read_text(), "original cases")
        self.assertFalse((self.root / "summary.json").exists())

    def test_refuses_protected_input_and_hard_link_before_publishing(self):
        for alias in (False, True):
            with self.subTest(hard_link=alias):
                out = self.root / str(alias)
                out.mkdir()
                target = out / "report.html"
                protected = self.root / "cases.json" if alias else target
                protected.write_text("preserve", encoding="utf-8")
                if alias:
                    target.hardlink_to(protected)
                with self.assertRaisesRegex(UsageError, "overwrite"):
                    write_report(out, [], self.manifest, protected_inputs=(protected,))
                self.assertTrue(target.samefile(protected))
                self.assertEqual(target.read_text(), "preserve")
                self.assertFalse((out / "findings.json").exists())

    def test_unwritable_out_is_usage_error(self):
        with self.assertRaises(UsageError):
            write_report(self.manifest, [], self.manifest)
