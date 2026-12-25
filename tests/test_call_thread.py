"""A Python function called from JavaScript runs the way plain Python runs it.

Plain Python runs on one thread, one statement at a time. Many libraries rely
on that: sqlite3 connections, GUI toolkits, asyncio loops, and any global
counter. These tests make sure a call from the other language keeps that rule:
it runs on the thread that ran the blocks, one call at a time. When a call
waits for JavaScript, that thread must still be able to serve a callback.

Found by the to-do example (tests/test_showcase.py) on 15 Dec 2026, when calls
ran on extra threads, several at once.
"""

import os
import threading
import unittest
from unittest import mock

from tests.helpers import run_text

from omnic.adapters.base import Links
from omnic.errors import EXIT_BLOCK_FAILED, EXIT_OK


class CallThread(unittest.TestCase):
    def test_a_call_runs_on_the_main_thread(self):
        run = run_text("""
            import threading
            def where():
                return threading.current_thread() is threading.main_thread()

            const answers = await Promise.all([1, 2, 3, 4, 5, 6, 7, 8].map(() => python.where()));
            console.log(answers.every((answer) => answer === true));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "true\n"), run.failures)

    def test_calls_never_overlap(self):
        run = run_text("""
            import time
            running = 0
            most = 0
            def work(n):
                global running, most
                running += 1
                most = max(most, running)
                time.sleep(0.01)
                running -= 1
                return n

            const total = (await Promise.all([...Array(20).keys()].map((n) => python.work(n)))).reduce((a, b) => a + b, 0);
            console.log(total);

            print("at most", most, "at once")
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "190\nat most 1 at once\n"), run.failures)

    def test_sqlite_made_in_a_block_works_in_a_call(self):
        run = run_text("""
            import sqlite3
            db = sqlite3.connect(":memory:")
            db.execute("create table notes (text text)")
            def add(text):
                db.execute("insert into notes values (?)", (text,))
                return db.execute("select count(*) from notes").fetchone()[0]

            for (const text of ["a", "b", "c"]) await python.add(text);
            console.log(await python.add("d"));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "4\n"), run.failures)

    def test_a_nested_call_still_answers(self):
        # Python -> JavaScript -> Python must not wait for itself, even with
        # one thread: the waiting call keeps serving calls that come in.
        run = run_text("""
            import threading
            def inner(n):
                return [n + 1, threading.current_thread() is threading.main_thread()]
            def outer(n):
                return javascript.middle(n)

            async function middle(n) { return await python.inner(n * 10); }

            console.log(JSON.stringify(await python.outer(4)));
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "[41,true]\n")


class BusyBlock(unittest.TestCase):
    # A short wait keeps these tests fast; the default is 30 seconds.
    def setUp(self):
        patch = mock.patch.dict(os.environ, {"OMNIC_CALL_WAIT_SECONDS": "2"})
        patch.start()
        self.addCleanup(patch.stop)

    def test_calls_queued_behind_slow_calls_all_answer(self):
        # Plain Python serves one call after another, however long the queue.
        # Only a block that keeps the thread busy may make a call give up.
        run = run_text("""
            import time
            def slow(n):
                time.sleep(0.6)
                return n

            const answers = await Promise.all([...Array(10).keys()].map((n) => python.slow(n)));
            console.log(answers.join(","));
        """, timeout=60)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "0,1,2,3,4,5,6,7,8,9\n"), run.failures)

    def test_a_call_stuck_behind_a_stuck_call_gives_up_and_names_it(self):
        # wait_gate holds the only Python thread until open_gate runs, which
        # can never happen. open_gate must fail, naming wait_gate, not wait
        # for ever. (wait_gate gives up after 6 s so a regression cannot hang.)
        run = run_text("""
            import threading
            gate = threading.Event()
            def wait_gate():
                return gate.wait(6)
            def open_gate():
                gate.set()
                print("opened")

            const waiting = python.wait_gate();
            try { await python.open_gate(); } catch (error) { console.log(error.message); }
            console.log("gate opened:", await waiting);
        """, timeout=30)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertIn("2 seconds", run.stdout)
        self.assertIn("`wait_gate`", run.stdout)
        self.assertNotIn("opened\n", run.stdout.replace("gate opened", ""))
        self.assertTrue(run.stdout.endswith("gate opened: false\n"), run.stdout)

    def test_a_call_waits_for_the_block_to_end(self):
        run = run_text("""
            [python]
            import time
            def read_phase():
                return phase

            [javascript]
            function arm() {
              setTimeout(async () => {
                console.log("sent");
                console.log(await python.read_phase());
              }, 100);
            }

            [python]
            phase = "busy"
            javascript.arm()
            time.sleep(0.5)
            phase = "done"
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "sent\ndone\n"), run.failures)

    def test_an_expired_call_never_runs_even_when_the_block_finishes(self):
        # The JS catch releases the Python block. A queued call that still
        # ran afterwards would print "too late" before the next Python block.
        run = run_text("""
            [python]
            import time
            from pathlib import Path
            def mark():
                print("too late")

            [javascript]
            function arm() {
              setTimeout(async () => {
                try { await python.mark(); }
                catch (error) { console.log(error.message); }
                finally { require("fs").writeFileSync(__filename + ".done", ""); }
              }, 100);
            }

            [python]
            javascript.arm()
            while not Path(__file__ + ".done").exists():
                time.sleep(0.02)

            [python]
            print("finished")
        """, timeout=12)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertIn("2 seconds", run.stdout)
        self.assertIn("test.poly", run.stdout)
        self.assertIn("line 17", run.stdout)
        self.assertNotIn("too late", run.stdout)
        self.assertTrue(run.stdout.endswith("finished\n"), run.stdout)

    def test_uncaught_busy_error_stops_a_block_with_no_time_limit(self):
        # The outer timer keeps a regression from hanging the test suite.
        cancel = threading.Event()
        guard = threading.Timer(12, cancel.set)
        guard.start()
        try:
            run = run_text("""
                [python]
                import threading
                gate = threading.Event()
                def release():
                    gate.set()

                [javascript]
                function arm() {
                  setTimeout(async () => { await python.release(); }, 100);
                }

                [python]
                javascript.arm()
                gate.wait()
            """, timeout=0, cancel=cancel)
        finally:
            guard.cancel()
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED, run.failures)
        self.assertEqual(run.error.line, 9)
        self.assertIn("line 13", run.error.message)
        self.assertIn("2 seconds", run.error.message)


class WaitLimitSetting(unittest.TestCase):
    def test_bad_values_fall_back_to_30_seconds(self):
        # 0 once stopped the timer thread, so a stuck call hung every call behind it.
        import importlib.util
        from tests.helpers import SRC
        spec = importlib.util.spec_from_file_location(
            "omnic_python_worker_for_test", SRC / "omnic" / "adapters" / "workers" / "python_worker.py")
        worker = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(worker)
        for text, seconds in [("0", 30), ("-1", 30), ("nan", 30), ("inf", 30), ("soon", 30),
                              ("", 30), ("2", 2), ("0.5", 0.5)]:
            with mock.patch.dict(os.environ, {"OMNIC_CALL_WAIT_SECONDS": text}):
                self.assertEqual(worker._wait_limit(), seconds, text)


class BusyBlockThroughOmnic(BusyBlock):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(Links, "for_this_run", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)


if __name__ == "__main__":
    unittest.main()
