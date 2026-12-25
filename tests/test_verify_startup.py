"""Keep verifier CLI startup independent of the .poly execution stack."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

class VerifierStartup(unittest.TestCase):
    def test_verify_path_does_not_import_poly_engine(self):
        src = Path(__file__).resolve().parents[1] / "src"
        run = subprocess.run(
            [sys.executable, "-c", "import json,sys; from omnic.cli import main; "
             "rc=main(['verify']); print(json.dumps([rc, sorted(sys.modules)]))"],
            env={**os.environ, "PYTHONPATH": str(src)}, capture_output=True, text=True,
            check=True, timeout=30,
        )
        rc, loaded = json.loads(run.stdout)
        self.assertEqual(rc, 2)
        self.assertIn("give two files", run.stderr)
        self.assertFalse({"omnic.engine", "omnic.plan", "omnic.output",
                          "omnic.report"}.intersection(loaded))
