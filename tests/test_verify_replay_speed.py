"""Replay executes its history, but only projects the requested observation."""

import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.helpers import SRC  # noqa: F401 (select this checkout)
from omnic import verify_api as api


@unittest.skipUnless(shutil.which("node"), "requires Node.js")
class ReplayProjectionTests(unittest.TestCase):
    def test_reset_and_state_match_without_materializing_intermediate_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            left = Path(folder) / "ledger.py"
            right = Path(folder) / "ledger.mjs"
            left.write_text("total=0\ndef add(n):\n global total\n total+=n\n return total\n",
                            encoding="utf-8")
            right.write_text("let total=0; export function add(n) { total+=n; return total; }",
                             encoding="utf-8")
            cases = [dict(id=str(i), function="add", args=[n])
                     for i, n in enumerate((2, 2**60+1, 4, 5))]
            groups = [dict(id="ledger", left=left, right=right, cases=cases)]
            rows = api.compare_groups(groups)
            self.assertEqual([r["status"] for r in rows],
                             ["same", "incomplete", "same", "same"])
            self.assertEqual(rows[-1]["left"]["value"], 9)
            with patch.object(api, "_observation", wraps=api._observation) as project:
                self.assertEqual(api.replay_case(groups, "ledger", "3"), rows[-1])
                self.assertEqual(project.call_count, 2)
