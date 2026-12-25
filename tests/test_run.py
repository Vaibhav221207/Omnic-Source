"""Whole programs: file order, data exchange, stopping, timeouts, cleanup."""

import tempfile
import threading
import unittest
from pathlib import Path

from tests.helpers import pid_alive, run_text

from omnic.errors import (
    EXIT_BLOCK_FAILED,
    EXIT_INTERRUPTED,
    EXIT_NOT_RUNNABLE,
    EXIT_OK,
    EXIT_TIMEOUT,
)


class DataExchange(unittest.TestCase):
    def test_python_to_javascript_and_back(self):
        run = run_text("""
            [python]
            shared["number"] = sum([2, 3, 5])
            print("Python produced", shared["number"])
            [javascript]
            shared.number *= 3;
            console.log("JavaScript changed it to", shared.number);
            [python]
            print("Python reads", shared["number"])
        """)
        self.assertEqual(run.exit_code, EXIT_OK)
        self.assertEqual(run.stdout, "Python produced 10\nJavaScript changed it to 30\nPython reads 30\n")
        self.assertEqual([language for language, _, _ in run.outputs],
                         ["python", "javascript", "python"])

    def test_headerless_program_runs_in_file_order(self):
        run = run_text("""
            import math
            radius = 3
            shared["area"] = round(math.pi * radius ** 2, 2)
            const label = `Area is ${shared.area}`;
            shared.label = label.toUpperCase();
            print(shared["label"])
        """)
        self.assertEqual(run.exit_code, EXIT_OK)
        self.assertEqual(run.stdout, "AREA IS 28.27\n")

    def test_every_supported_type_round_trips(self):
        run = run_text("""
            [python]
            shared["data"] = {"text": "héllo", "yes": True, "none": None, "n": 3,
                              "f": 2.5, "list": [1, [2, {"k": "v"}]]}
            [javascript]
            shared.copy = JSON.parse(JSON.stringify(shared.data));
            shared.kinds = [typeof shared.data.text, typeof shared.data.yes,
                            shared.data.none === null, Array.isArray(shared.data.list)];
            [python]
            assert shared["copy"] == shared["data"], shared
            assert shared["kinds"] == ["string", "boolean", True, True], shared["kinds"]
            print("ok")
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "ok\n"))

    def test_a_variable_the_other_language_mentions_crosses(self):
        # Changed on purpose with the automatic-sharing rule (tests/test_automatic.py):
        # before it, `typeof secret` in JavaScript was "undefined". A name that
        # only one language mentions still stays local; see
        # test_automatic.ExplicitSharingIsUnchanged.
        run = run_text("""
            [python]
            secret = 5
            shared["copy"] = secret
            [javascript]
            shared.seen = typeof secret;
            shared.copy = 15;
            [python]
            print(secret, shared["copy"], shared["seen"])
        """)
        self.assertEqual(run.stdout, "5 15 number\n")

    def test_deleted_entry_does_not_come_back(self):
        run = run_text("""
            [python]
            shared["a"] = 1
            shared["b"] = 2
            [javascript]
            delete shared.a;
            [python]
            print(sorted(shared))
        """)
        self.assertEqual(run.stdout, "['b']\n")

    def test_missing_entry_differs_from_null(self):
        run = run_text("""
            [javascript]
            shared.empty = null;
            [python]
            print("empty" in shared, shared["empty"], "missing" in shared)
        """)
        self.assertEqual(run.stdout, "True None False\n")

    def test_functions_see_the_latest_shared_data(self):
        run = run_text("""
            [python]
            def show():
                print(shared["n"])
            shared["n"] = 1
            [javascript]
            shared.n = 2;
            [python]
            show()
        """)
        self.assertEqual(run.stdout, "2\n")


class Stopping(unittest.TestCase):
    def test_first_failure_stops_later_blocks(self):
        run = run_text("""
            [python]
            print("one")
            [javascript]
            console.log("two");
            throw new Error("stop here");
            [python]
            print("never")
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertEqual(run.stdout, "one\ntwo\n")
        language, error = run.failures[0]
        self.assertEqual((language, error.kind, error.line), ("javascript", "runtime", 5))
        self.assertEqual(run.blocks_started, [0, 1])

    def test_failed_block_does_not_publish_shared_data(self):
        # A JavaScript worker started before the failure never sees the
        # failing block's changes.
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "marker.txt"
            run = run_text(f"""
                [python]
                shared["value"] = "good"
                [python]
                shared["value"] = "bad"
                raise RuntimeError("fails after changing shared")
                [javascript]
                require("fs").writeFileSync({str(marker)!r}, shared.value);
            """)
            self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
            self.assertFalse(marker.exists())

    def test_error_line_in_headerless_program(self):
        run = run_text("""
            print("fine")
            # a comment that Python and JavaScript would both trip over // really

            console.log("also fine");
            print(1 / 0)
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertEqual(run.error.line, 5)
        self.assertIn("ZeroDivisionError", run.error.message)

    def test_unsupported_shared_value_stops_the_run(self):
        run = run_text("""
            [python]
            shared["bad"] = {1, 2}
            [javascript]
            console.log("never");
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertEqual(run.error.kind, "shared")
        self.assertEqual(run.stdout, "")

    def test_strict_rejection_happens_before_any_side_effect(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "marker.txt"
            run = run_text(f"""
                open({str(marker)!r}, "w").write("ran")
                shared["count"] = 7 // 2
                console.log("the code after it is JavaScript, so it cannot be predicted");
            """)
            self.assertEqual(run.exit_code, EXIT_NOT_RUNNABLE)
            self.assertFalse(marker.exists())
            self.assertEqual(run.blocks_started, [])
            self.assertEqual(run.not_runnable_plan.errors[0].kind, "unresolved")

    def test_permissive_runs_the_same_program(self):
        run = run_text("""
            shared["count"] = 7 // 2
            print(shared["count"])
        """, permissive=True)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "3\n"))

    def test_syntax_error_anywhere_stops_everything_before_it_starts(self):
        run = run_text("""
            [python]
            print("would run first")
            [javascript]
            const = broken;
        """)
        self.assertEqual(run.exit_code, EXIT_NOT_RUNNABLE)
        self.assertEqual(run.stdout, "")


class TimeoutsAndCleanup(unittest.TestCase):
    PIDS = """
        [python]
        import os
        shared["python_pid"] = os.getpid()
        [javascript]
        shared.node_pid = process.pid;
        [python]
        print(shared["python_pid"], shared["node_pid"])
    """

    def pids(self, run):
        return [int(part) for part in run.stdout.split()[:2]]

    def test_workers_end_after_success(self):
        run = run_text(self.PIDS)
        self.assertEqual(run.exit_code, EXIT_OK)
        for pid in self.pids(run):
            self.assertFalse(pid_alive(pid))

    def test_workers_end_after_failure(self):
        run = run_text(self.PIDS + "        [javascript]\n        throw new Error('x');\n")
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        for pid in self.pids(run):
            self.assertFalse(pid_alive(pid))

    def test_timeout_stops_run_and_workers(self):
        run = run_text(self.PIDS + """        [javascript]
        while (true) {}
        [python]
        print("never")
""", timeout=1.0)
        self.assertEqual(run.exit_code, EXIT_TIMEOUT)
        self.assertEqual(run.error.kind, "timeout")
        self.assertNotIn("never", run.stdout)
        for pid in self.pids(run):
            self.assertFalse(pid_alive(pid))

    def test_stop_request_ends_run_and_workers(self):
        cancel = threading.Event()
        threading.Timer(1.0, cancel.set).start()
        run = run_text(self.PIDS + """        [python]
        while True:
            pass
""", cancel=cancel)
        self.assertEqual(run.exit_code, EXIT_INTERRUPTED)
        for pid in self.pids(run):
            self.assertFalse(pid_alive(pid))

    def test_scratch_directory_is_removed(self):
        seen = {}
        from omnic import engine

        original = engine.tempfile.mkdtemp

        def remember(*args, **kwargs):
            seen["path"] = original(*args, **kwargs)
            return seen["path"]

        engine.tempfile.mkdtemp = remember
        try:
            run_text('[python]\nprint("x")\n')
        finally:
            engine.tempfile.mkdtemp = original
        self.assertFalse(Path(seen["path"]).exists())


if __name__ == "__main__":
    unittest.main()
