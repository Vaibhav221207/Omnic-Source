"""Contract tests for importing already-authored verifier case data."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from tests.helpers import ROOT
from omnic.errors import UsageError
from omnic.verify_case_file import load_cases


class CaseFileTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def file(self, name, raw):
        path = self.folder / name
        path.write_bytes(raw if isinstance(raw, bytes) else raw.encode("utf-8"))
        return path

    def test_json_bom_order_explicit_ids_fallback_preserves_raw_values(self):
        wide = (1 << 53) + 1
        tagged = {"$v": "bigint", "digits": str(wide)}
        data = [{"id": "named", "function": "g", "args": [wide, tagged]},
                [1], {"function": None, "args": []}, {"args": ["last"]}]
        path = self.file("cases.JSON", b"\xef\xbb\xbf" + json.dumps(data).encode())
        self.assertEqual(load_cases(path, default_function="f"), [
            {"id": "named", "function": "g", "args": [wide, tagged]},
            {"id": "case-2", "function": "f", "args": [1]},
            {"id": "case-3", "function": "f", "args": []},
            {"id": "case-4", "function": "f", "args": ["last"]},
        ])

    def test_jsonl_alias_bom_crlf_blank_and_unicode_are_physical_lines(self):
        for suffix in ("jsonl", "ndjson"):
            with self.subTest(suffix=suffix):
                path = self.file("cases." + suffix, '\ufeff\r\n\t \r\n["a\u2028b"]\r\n{"function":"g","args":[]}\r\n')
                self.assertEqual(load_cases(path, default_function="f"), [
                    {"id": "line-3", "function": "f", "args": ["a\u2028b"]},
                    {"id": "line-4", "function": "g", "args": []},
                ])

    def test_empty_batches_are_empty(self):
        for name, data in (("empty.json", "[]"), ("empty.jsonl", "\n\t\n")):
            self.assertEqual(load_cases(self.file(name, data)), [])

    def test_duplicate_ids_generated_before_or_after_explicit(self):
        for raw in ('[[],{"id":"case-1","args":[]}]',
                    '[{"id":"case-2","args":[]},[]]',
                    '[{"id":"a","args":[]},{"id":"a","args":[]}]'):
            with self.subTest(raw=raw), self.assertRaisesRegex(UsageError, "duplicate"):
                load_cases(self.file("cases.json", raw), default_function="f")
        with self.assertRaisesRegex(UsageError, "duplicate"):
            load_cases(self.file("cases.ndjson", '\n{"id":"line-3","args":[]}\n[]'), default_function="f")

    def test_strict_schema_and_values(self):
        for raw in ('{}', '[null]', '[{"args":1}]', '[{"argv":[]}]', '[{"args":[],"other":1}]',
                    '[{"args":[],"id":null}]', '[{"args":[],"id":1}]','[{"args":[],"id":" "}]',
                    '[{"args":[],"function":false}]', '[{"args":[],"function":""}]',
                    '[{"args":[{"$v":"not-a-tag"}]}]', '[[NaN]]', '[[Infinity]]',
                    '[[-Infinity]]', '[[1e999]]', '[[],]', '[{"args":[],"args":[1]}]',
                    '[[{"nested":{"x":1,"x":2}}]]'):
            with self.subTest(raw=raw), self.assertRaises(UsageError):
                load_cases(self.file("bad.json", raw), default_function="f")

    def test_absent_function_requires_explicit_fallback(self):
        for raw in ('[[]]', '[{"args":[]}]', '[{"function":null,"args":[]}]'):
            with self.subTest(raw=raw), self.assertRaisesRegex(UsageError, "function"):
                load_cases(self.file("unnamed.json", raw))
        for bad in ("", "   ", 0):
            with self.subTest(bad=bad), self.assertRaisesRegex(UsageError, "function"):
                load_cases(self.file("unnamed.json", "[[]]"), default_function=bad)

    def test_jsonl_rejects_malformed_line_at_physical_line_number(self):
        for bad in ('[x]', '[1,]', '[] []', '[{"a":1,"a":2}]', '[NaN]', '\u00a0'):
            with self.subTest(bad=bad), self.assertRaisesRegex(UsageError, "line 3"):
                load_cases(self.file("bad.jsonl", "[]\n\n"+bad), default_function="f")

    def test_file_errors_and_unknown_extension(self):
        for path in (self.file("bad.json", b"[\xff]"), self.file("ambiguous.txt", "[]"),
                     self.folder / "does-not-exist.json"):
            with self.subTest(path=path), self.assertRaises(UsageError):
                load_cases(path)
