"""Errors point to the right `.poly` lines, including through calls.

The file is run by a relative name, as it usually is from a terminal.
"""

import tempfile
import unittest
from pathlib import Path

from tests.helpers import poly, run_cli


class CallErrors(unittest.TestCase):
    def failure(self, source):
        """Run `source` as t.poly and return what Omnic printed about the error."""
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "t.poly").write_text(poly(source), encoding="utf-8")
            done = run_cli("run", "t.poly", cwd=folder)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        return done.stderr

    def test_a_failed_call_is_reported_at_the_line_that_made_it(self):
        report = self.failure("""
            [python]
            def boom():
                return 1 / 0

            [javascript]
            function go() {
              return python.boom();
            }
            await go();
        """)
        self.assertIn("t.poly:7: error", report)
        self.assertIn("python.boom failed (line 3)", report)

    def test_the_line_inside_the_called_javascript_function_is_named(self):
        report = self.failure("""
            [javascript]
            function boom() {
              throw new Error("bad");
            }

            [python]
            def go():
                javascript.boom()
            go()
        """)
        self.assertIn("t.poly:8: error", report)
        self.assertIn("javascript.boom failed (line 3)", report)

    def test_a_chain_of_calls_names_every_line(self):
        report = self.failure("""
            [python]
            def inner():
                javascript.boom()

            [javascript]
            function boom() { null.x; }
            await python.inner();
        """)
        self.assertIn("t.poly:7: error", report)
        self.assertIn("python.inner failed (line 3)", report)
        self.assertIn("javascript.boom failed (line 6)", report)

    def test_a_call_nobody_awaits_is_still_reported_where_it_was_made(self):
        report = self.failure("""
            [python]
            x = 1

            [javascript]
            python.missing(x);
        """)
        self.assertIn("t.poly:5: error", report)

    def test_a_value_that_cannot_be_passed_is_reported_at_the_call(self):
        report = self.failure("""
            [python]
            def take(v):
                return v

            [javascript]
            await python.take(new Map());
        """)
        self.assertIn("t.poly:6: error", report)
        self.assertNotIn("line 7", report)


if __name__ == "__main__":
    unittest.main()
