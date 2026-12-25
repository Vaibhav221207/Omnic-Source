"""Offline manifest loading: no observers or user modules are imported."""

import json
import tempfile
import unittest
from pathlib import Path

from tests.helpers import SRC  # puts src on sys.path
from omnic.errors import UsageError
from omnic.verify_manifest import load_manifest


class ManifestLoaderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="omnic-manifest-input-")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "checks.json"

    def test_paths_anchor_to_manifest_not_working_directory(self):
        absolute = str(self.path.parent / "other files" / "right.mjs")
        cases = [{"id": "c1", "function": "paint", "args": ["\u2603", {"v": 2}]}]
        group = {"id": "palette", "left": "src files/left.py", "right": absolute, "cases": cases}
        self.path.write_text(json.dumps({"groups": [group]}, ensure_ascii=False), encoding="utf-8-sig")
        self.assertEqual(load_manifest(self.path), [
            dict(group, left=str(self.path.parent / "src files" / "left.py"), right=absolute)])
        self.assertFalse((self.path.parent / "src files" / "left.py").exists())

    def test_empty_manifest(self):
        self.path.write_text('{"groups":[]}', encoding="utf-8")
        self.assertEqual(load_manifest(self.path), [])

    def test_rejects_missing_file_bad_json_and_duplicate_fields(self):
        with self.assertRaisesRegex(UsageError, "checks.json"):
            load_manifest(self.path)
        for bad in (b'\xff', b'{"groups":', b'{"groups":[],"groups":[]}',
                    b'{"groups":[{"id":"x","id":"y"}]}', b'{"groups":[],"extra":NaN}'):
            with self.subTest(bad=bad):
                self.path.write_bytes(bad)
                with self.assertRaisesRegex(UsageError, "checks.json"):
                    load_manifest(self.path)

    def test_rejects_ambiguous_envelope_or_group_shapes(self):
        group = {"id": "one", "left": "l.py", "right": "r.js", "cases": []}
        for data in ([], {}, {"groups": {}}, {"groups": [], "ignored": True},
                     {"groups": [None]}, {"groups": [dict(group, **{"left": ""})]},
                     {"groups": [dict(group, right=12)]}, {"groups": [dict(group, left="a\0.py")]},
                     {"groups": [dict(group, cases={})]}):
            with self.subTest(data=data):
                self.path.write_text(json.dumps(data), encoding="utf-8")
                with self.assertRaisesRegex(UsageError, "checks.json"):
                    load_manifest(self.path)
