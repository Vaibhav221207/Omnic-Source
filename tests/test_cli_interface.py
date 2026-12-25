"""The command line as other programs see it.

Omnic Studio depends on exactly these things: exit codes, the JSON printed by
`inspect --json` and `doctor --json`, and the event lines printed by
`run --events`. docs/CLI_INTERFACE.md describes them; these tests hold them still.
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tests.helpers import SRC, pid_alive, poly, run_cli

import omnic

HELLO = """
    [python]
    shared["n"] = 2
    print("py", shared["n"])
    [javascript]
    shared.n += 1;
    console.log("js", shared.n);
"""


def events(result):
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


class Basics(unittest.TestCase):
    def test_version(self):
        result = run_cli("--version")
        self.assertEqual((result.returncode, result.stdout.strip()), (0, f"omnic {omnic.__version__}"))

    def test_no_command_prints_help_and_fails(self):
        result = run_cli()
        self.assertEqual(result.returncode, 2)
        self.assertIn("not a security sandbox", " ".join(result.stdout.split()))

    def test_help_states_the_trust_model(self):
        text = " ".join(run_cli("run", "--help").stdout.split())
        self.assertIn("not a security sandbox", text)

    def test_missing_file(self):
        result = run_cli("run", "no-such-file.poly")
        self.assertEqual(result.returncode, 2)
        self.assertIn("does not exist", result.stderr)

    def test_folder_instead_of_file(self):
        result = run_cli("run", ".")
        self.assertEqual(result.returncode, 2)
        self.assertIn("folder", result.stderr)

    def test_file_that_is_not_utf8(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.poly"
            path.write_bytes(b"[python]\nprint('\xff\xfe')\n")
            result = run_cli("run", str(path))
        self.assertEqual(result.returncode, 2)
        self.assertIn("UTF-8", result.stderr)

    def test_bad_timeouts_are_refused(self):
        for value in ("-1", "nan", "inf", "soon"):
            with self.subTest(value=value):
                result = run_cli("run", "x.poly", "--timeout", value)
                self.assertEqual(result.returncode, 2)

    def test_strict_and_permissive_cannot_be_combined(self):
        self.assertEqual(run_cli("run", "x.poly", "--strict", "--permissive").returncode, 2)


class TextOutput(unittest.TestCase):
    def test_labels(self):
        result = run_cli("run", "FILE", text=HELLO)
        self.assertEqual((result.returncode, result.stdout), (0, "[python] py 2\n[javascript] js 3\n"))

    def test_no_labels(self):
        result = run_cli("run", "FILE", "--no-labels", text=HELLO)
        self.assertEqual(result.stdout, "py 2\njs 3\n")

    def test_partial_lines_are_labelled_once(self):
        result = run_cli("run", "FILE", text="""
            [python]
            import sys
            sys.stdout.write("a")
            sys.stdout.write("b\\nc")
        """)
        self.assertEqual(result.stdout, "[python] ab\n[python] c\n")

    def test_runtime_error_format_and_exit_code(self):
        result = run_cli("run", "FILE", text="""
            [python]
            def f():
                return 1 / 0
            f()
        """)
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stderr, r"test\.poly:3: error in Python block: ZeroDivisionError")
        self.assertIn("line 4", result.stderr)
        self.assertIn("line 3 in f", result.stderr)
        self.assertIn("Later blocks were not run", result.stderr)

    def test_unresolved_explains_and_runs_nothing(self):
        result = run_cli("run", "FILE", text='shared["count"] = 7 // 2\n')
        self.assertEqual((result.returncode, result.stdout), (3, ""))
        self.assertRegex(result.stderr, r"test\.poly:1: error: Line 1 could be Python or JavaScript")
        self.assertIn("Nothing was run", result.stderr)

    def test_permissive_warns_on_stderr(self):
        result = run_cli("run", "FILE", "--permissive", "--no-predict",
                         text='shared["count"] = 7 // 2\nprint(shared["count"])\n')
        self.assertEqual((result.returncode, result.stdout), (0, "[python] 3\n"))
        self.assertIn("warning", result.stderr)
        self.assertIn("permissive", result.stderr)

    def test_predicted_lines_get_one_note(self):
        program = 'print("a")\nshared["half"] = 9 // 2\nprint(shared["half"])\n'
        result = run_cli("run", "FILE", text=program)
        self.assertEqual((result.returncode, result.stdout), (0, "[python] a\n[python] 4\n"))
        self.assertRegex(result.stderr, r"test\.poly: note: predicted the language of line 2 from nearby code")
        self.assertEqual(result.stderr.count("\n"), 1)
        events_result = run_cli("run", "FILE", "--events", text=program)
        start = json.loads(events_result.stdout.splitlines()[0])
        self.assertEqual([(n["kind"], n["line"], n["severity"]) for n in start["notices"]],
                         [("predicted", 2, "info")])
        refused = run_cli("run", "FILE", "--no-predict", text=program)
        self.assertEqual(refused.returncode, 3)

    def test_timeout_exit_code(self):
        result = run_cli("run", "FILE", "--timeout", "1", text="[python]\nwhile True:\n    pass\n")
        self.assertEqual(result.returncode, 5)
        self.assertIn("1 second limit", result.stderr)

    def test_unicode_survives_a_pipe(self):
        result = run_cli("run", "FILE", text='[python]\nprint("héllo ☃")\n',
                         env={"PYTHONIOENCODING": "utf-8"})
        self.assertEqual(result.stdout, "[python] héllo ☃\n")


class InspectJson(unittest.TestCase):
    def test_schema_and_fields(self):
        result = run_cli("inspect", "FILE", "--json", text="""
            [python]
            x = 1
            [auto]
            console.log("a");
            y = 5 // js
            shared["count"] = 7 // 2
        """)
        self.assertEqual(result.returncode, 3)
        report = json.loads(result.stdout)
        self.assertEqual(report["schema"], "omnic.inspect/1")
        self.assertEqual(report["omnic_version"], omnic.__version__)
        self.assertEqual(report["mode"], "strict")
        self.assertFalse(report["runnable"])
        self.assertEqual(report["line_count"], 6)
        self.assertEqual([h["line"] for h in report["headers"]], [1, 3])
        self.assertEqual(report["tags"], [{"line": 5, "language": "javascript", "column": 7, "end_column": 12}])
        names = {language["name"] for language in report["languages"]}
        self.assertEqual(names, {"python", "javascript", "c", "html", "css"})
        for language in report["languages"]:
            for key in ("display_name", "aliases", "header", "tag", "requirements", "available",
                        "version", "executable", "problem", "hint", "persistent_state", "needs_build"):
                self.assertIn(key, language)
        statements = report["statements"]
        self.assertEqual([(s["start_line"], s["language"], s["method"], s["status"]) for s in statements], [
            (2, "python", "header", "resolved"),
            (4, "javascript", "names", "resolved"),
            (5, "javascript", "tag", "resolved"),
            (6, None, None, "unresolved"),
        ])
        unresolved = statements[3]
        self.assertEqual([(c["language"], c["syntax"], c["possible"]) for c in unresolved["candidates"]],
                         [("python", "ok", True), ("javascript", "ok", True)])
        self.assertTrue(unresolved["notes"])
        self.assertEqual(statements[0]["candidates"][1]["syntax"], "unchecked")
        problem = report["problems"][0]
        self.assertEqual((problem["kind"], problem["severity"], problem["line"], problem["statement"]),
                         ("unresolved", "error", 6, 3))
        self.assertEqual([(b["language"], b["start_line"]) for b in report["blocks"]],
                         [("python", 2), ("javascript", 4)])

    def test_runnable_file_exits_zero(self):
        result = run_cli("inspect", "FILE", "--json", text=HELLO)
        self.assertEqual(result.returncode, 0)
        self.assertTrue(json.loads(result.stdout)["runnable"])

    def test_stdin_text_with_a_file_name(self):
        result = run_cli("inspect", "unsaved.poly", "--json", "--stdin",
                         stdin='print("from the editor buffer")\n')
        report = json.loads(result.stdout)
        self.assertEqual(report["file"], "unsaved.poly")
        self.assertEqual(report["statements"][0]["language"], "python")

    def test_inspection_never_runs_user_code(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "marker.txt"
            program = poly(f"""
                [python]
                open({str(marker)!r}, "w").write("ran")
                [javascript]
                require("fs").writeFileSync({str(marker)!r}, "ran");
                [auto]
                open({str(marker)!r}, "w").write("ran")
            """)
            for extra in ([], ["--json"], ["--permissive"]):
                result = run_cli("inspect", "FILE", *extra, text=program)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse(marker.exists())

    def test_text_report(self):
        result = run_cli("inspect", "FILE", text=HELLO)
        self.assertIn("Python", result.stdout)
        self.assertIn("header", result.stdout)
        self.assertIn("Nothing was executed", result.stdout)

    def test_permissive_report_marks_guesses(self):
        result = run_cli("inspect", "FILE", "--json", "--permissive", text='shared["a"] = 7 // 2\n')
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(report["mode"], "permissive")
        self.assertEqual((report["statements"][0]["status"], report["statements"][0]["method"]),
                         ("guessed", "guess"))
        self.assertEqual(report["problems"][0]["severity"], "warning")


class RunEvents(unittest.TestCase):
    def test_successful_run(self):
        result = run_cli("run", "FILE", "--events", text=HELLO)
        stream = events(result)
        self.assertEqual(result.returncode, 0)
        self.assertEqual([e["event"] for e in stream], [
            "start", "block_start", "output", "block_end",
            "block_start", "output", "block_end", "end",
        ])
        self.assertEqual(stream[0]["schema"], "omnic.run/1")
        self.assertEqual(stream[0]["blocks"], 2)
        self.assertEqual(stream[1], {"event": "block_start", "index": 0, "language": "python",
                                     "start_line": 2, "end_line": 3})
        self.assertEqual(stream[2], {"event": "output", "index": 0, "language": "python",
                                     "stream": "stdout", "text": "py 2\n"})
        self.assertTrue(stream[3]["ok"])
        self.assertEqual(stream[-1], {"event": "end", "exit_code": 0, "ok": True})

    def test_failed_run(self):
        result = run_cli("run", "FILE", "--events", text="""
            [javascript]
            function f() {
              throw new TypeError("nope");
            }
            f();
            [python]
            print("never")
        """)
        stream = events(result)
        self.assertEqual(result.returncode, 1)
        error = next(e for e in stream if e["event"] == "error")
        self.assertEqual((error["kind"], error["language"], error["line"], error["index"]),
                         ("runtime", "javascript", 3, 0))
        self.assertEqual(error["message"], "TypeError: nope")
        self.assertEqual(error["trace"], [{"line": 5, "function": ""}, {"line": 3, "function": "f"}])
        self.assertTrue(error["file"].endswith("test.poly"))
        self.assertEqual(stream[-1], {"event": "end", "exit_code": 1, "ok": False})
        self.assertNotIn("never", result.stdout)

    def test_not_runnable(self):
        result = run_cli("run", "FILE", "--events", text='shared["count"] = 7 // 2\n')
        stream = events(result)
        self.assertEqual(result.returncode, 3)
        self.assertEqual([e["event"] for e in stream], ["not_runnable", "end"])
        self.assertEqual(stream[0]["problems"][0]["kind"], "unresolved")
        self.assertEqual(stream[1]["exit_code"], 3)

    def test_warnings_in_start_event(self):
        result = run_cli("run", "FILE", "--events", "--permissive", text='shared["a"] = 7 // 2\n')
        self.assertEqual(events(result)[0]["warnings"][0]["kind"], "guess")

    def test_stderr_stream_and_non_ascii(self):
        result = run_cli("run", "FILE", "--events",
                         text='[python]\nimport sys\nprint("é☃", file=sys.stderr)\n')
        output = next(e for e in events(result) if e["event"] == "output")
        self.assertEqual((output["stream"], output["text"]), ("stderr", "é☃\n"))
        self.assertTrue(result.stdout.isascii())


class Doctor(unittest.TestCase):
    def test_json_report(self):
        result = run_cli("doctor", "--json")
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(report["schema"], "omnic.doctor/1")
        self.assertEqual(report["interface_version"], 1)
        self.assertTrue(report["ok"])
        self.assertEqual([language["name"] for language in report["languages"]],
                         ["python", "javascript", "c", "html", "css"])

    def test_missing_node_is_explained(self):
        env = {"OMNIC_NODE": "definitely-not-node-xyz"}
        result = run_cli("doctor", env=env)
        self.assertEqual(result.returncode, 4)
        self.assertIn("[missing] JavaScript", result.stdout)
        self.assertIn("nodejs.org", result.stdout)
        report = json.loads(run_cli("doctor", "--json", env=env).stdout)
        self.assertFalse(report["ok"])
        javascript = report["languages"][1]
        self.assertFalse(javascript["available"])
        self.assertTrue(javascript["problem"] and javascript["hint"])

    def test_missing_node_python_headers_still_run(self):
        result = run_cli("run", "FILE", env={"OMNIC_NODE": "definitely-not-node-xyz"},
                         text='[python]\nprint("still works")\n')
        self.assertEqual((result.returncode, result.stdout), (0, "[python] still works\n"))

    def test_missing_node_javascript_block_exits_4_and_runs_nothing(self):
        result = run_cli("run", "FILE", env={"OMNIC_NODE": "definitely-not-node-xyz"},
                         text='[python]\nprint("never")\n[javascript]\nconsole.log(1);\n')
        self.assertEqual((result.returncode, result.stdout), (4, ""))
        self.assertIn("JavaScript block cannot run", result.stderr)
        self.assertIn("nodejs.org", result.stderr)

    def test_missing_node_headerless_code_exits_4(self):
        result = run_cli("inspect", "FILE", "--json", env={"OMNIC_NODE": "definitely-not-node-xyz"},
                         text='print("x")\n')
        self.assertEqual(result.returncode, 4)
        report = json.loads(result.stdout)
        self.assertEqual(report["problems"][0]["kind"], "runtime")


class Stopping(unittest.TestCase):
    PROGRAM = poly("""
        [python]
        import os
        shared["pid"] = os.getpid()
        [javascript]
        console.log(shared.pid, process.pid);
        [python]
        while True:
            pass
    """)

    def start(self, *extra):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        path = Path(self.folder.name) / "loop.poly"
        path.write_text(self.PROGRAM, encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(SRC))
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(path), "--no-labels", "--timeout", "120", *extra],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env,
        )
        def tidy():
            if process.poll() is None:
                process.kill()
            process.wait()
            for stream in (process.stdin, process.stdout, process.stderr):
                try:
                    stream.close()
                except OSError:
                    pass

        self.addCleanup(tidy)
        pids = [int(part) for part in process.stdout.readline().split()]
        self.assertEqual(len(pids), 2)
        return process, pids

    def wait_until_gone(self, pids, seconds=10.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and any(pid_alive(pid) for pid in pids):
            time.sleep(0.1)
        return [pid for pid in pids if pid_alive(pid)]

    def test_run_that_finishes_while_stdin_stays_open_exits_cleanly(self):
        # Editors keep standard input open for the whole run.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "quick.poly"
        path.write_text('[python]\nprint("done")\n', encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(path), "--control-stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=dict(os.environ, PYTHONPATH=str(SRC)),
        )
        try:
            self.assertEqual(process.wait(timeout=30), 0)
            self.assertEqual(process.stdout.read(), "[python] done\n")
            self.assertEqual(process.stderr.read(), "")
        finally:
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()

    def test_stop_request_on_stdin(self):
        process, pids = self.start("--control-stdin")
        process.stdin.write("stop\n")
        process.stdin.flush()
        self.assertEqual(process.wait(timeout=15), 130)
        self.assertEqual(self.wait_until_gone(pids), [])

    def test_closing_stdin_stops_the_run(self):
        process, pids = self.start("--control-stdin")
        process.stdin.close()
        self.assertEqual(process.wait(timeout=15), 130)
        self.assertEqual(self.wait_until_gone(pids), [])

    @unittest.skipUnless(sys.platform == "win32", "job objects are a Windows feature")
    def test_workers_die_when_the_coordinator_is_killed(self):
        process, pids = self.start()
        self.assertTrue(all(pid_alive(pid) for pid in pids))
        process.kill()
        process.wait(timeout=15)
        self.assertEqual(self.wait_until_gone(pids), [])


if __name__ == "__main__":
    unittest.main()
