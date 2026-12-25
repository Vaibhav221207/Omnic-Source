"""Grouped comparisons preserve labels, isolation and replay history."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from tests.helpers import SRC  # noqa: F401  (puts src on the path)

from omnic import verify_api
from omnic.errors import UsageError


def case(key, amount, function="advance"):
    return {"id": key, "function": function, "args": [amount]}


@unittest.skipUnless(shutil.which("node"), "needs Node.js")
class VerifyGroupsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="omnic-groups-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.left = self.root / "left.py"
        self.right = self.root / "right.mjs"
        self.marker = self.root / "executed"
        self.left.write_text(
            "from pathlib import Path\n"
            f"Path({str(self.marker)!r}).touch()\n"
            "total = 0\n"
            "def advance(amount):\n"
            "    global total\n"
            "    total += amount\n"
            "    return total\n",
            encoding="utf-8",
        )
        self.right.write_text(
            "let total = 0;\n"
            "export function advance(amount) { total += amount * 2; return total; }\n",
            encoding="utf-8",
        )

    def group(self, name, cases):
        return {"id": name, "left": self.left, "right": self.right, "cases": cases}

    def test_groups_run_in_order_from_independent_worker_state(self):
        original = self.group("first", [case("step", 2), case("next", 5)])
        extension = self.group("second", [case("step", 3)])
        rows = verify_api.compare_groups([original, extension])
        self.assertEqual(
            [(row["group"], row["id"], row["left"]["value"], row["right"]["value"])
             for row in rows],
            [("first", "step", 2, 4), ("first", "next", 7, 14), ("second", "step", 3, 6)],
        )
        for row in rows:
            self.assertEqual(row["status"], "different")
            self.assertFalse(row["incomplete"])

    def test_replay_runs_through_target_in_its_group_without_other_imports(self):
        # Either importing the unrelated group or resolving the suffix would fail.
        unrelated = self.root / "unrelated.py"
        unrelated.write_text("raise RuntimeError('unrelated import')\n", encoding="utf-8")
        others = dict(self.group("elsewhere", [case("target", 99)]), left=unrelated)
        selected = self.group(
            "selected", [case("setup", 2), case("target", 5), case("suffix", 0, "missing")]
        )
        row = verify_api.replay_case([others, selected], "selected", "target")
        self.assertEqual((row["group"], row["id"], row["args"]), ("selected", "target", [5]))
        self.assertEqual((row["left"]["value"], row["right"]["value"]), (7, 14))
        self.assertEqual(row["status"], "different")
        self.assertFalse(row["incomplete"])

    def test_invalid_later_group_is_rejected_before_any_module_import(self):
        first = self.group("first", [case("initial", 1)])
        wrong_extension = self.root / "pair.txt"
        wrong_extension.write_text("", encoding="utf-8")
        late_invalid = (
            self.group("first", []),
            self.group("second", [case("repeat", 1), case("repeat", 2)]),
            dict(self.group("second", [case("ok", 1)]), right=self.root / "missing.mjs"),
            dict(self.group("second", [case("ok", 1)]), right=wrong_extension),
            self.group("second", None),
        )
        for invalid in late_invalid:
            with self.subTest(invalid=invalid):
                with self.assertRaises(UsageError) as error:
                    verify_api.compare_groups([first, invalid])
                self.assertIn(f"group 2 ({invalid['id']!r}):", str(error.exception))
                self.assertFalse(self.marker.exists())

    def test_replay_missing_target_does_not_start_workers(self):
        group = self.group("present", [case("present", 1)])
        for group_id, case_id in [("missing", "present"), ("present", "missing")]:
            with self.subTest(group=group_id, case=case_id):
                with self.assertRaises(UsageError):
                    verify_api.replay_case([group], group_id, case_id)
                self.assertFalse(self.marker.exists())

    def test_group_binds_each_reused_case_at_iteration_time(self):
        row = case("initial", 2)

        def cases():
            yield row
            row["id"] = "next"
            row["args"][0] = 5
            yield row

        results = verify_api.compare_groups([self.group("one", cases())])
        self.assertEqual([(r["id"], r["args"], r["left"]["value"]) for r in results],
                         [("initial", [2], 2), ("next", [5], 7)])
