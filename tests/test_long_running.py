"""Programs that keep running: `await`, timers, threads, and web servers."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from tests.helpers import SRC, pid_alive, plan_for, poly, run_cli, run_text

from omnic.errors import EXIT_BLOCK_FAILED, EXIT_INTERRUPTED, EXIT_OK, EXIT_TIMEOUT


class TopLevelAwait(unittest.TestCase):
    def test_await_in_a_block_and_names_survive(self):
        run = run_text("""
            const wait = (ms, value) => new Promise((done) => setTimeout(() => done(value), ms));
            const first = await wait(30, 5);
            let second = await wait(10, first * 2), third;
            const { a, b } = await wait(5, { a: 1, b: 2 });
            const [p, q] = await wait(5, [7, 8]);
            async function double(n) { return n * 2; }
            class Box { constructor(v) { this.v = v; } }
            shared.total = first + second + a + b + p + q;
            print("python sees", shared["total"])
            shared.later = (await double(new Box(4).v)) + (third === undefined ? 1 : 0);
            console.log("still here:", first, second, a, q, shared.later);
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "python sees 33\nstill here: 5 10 1 8 9\n")

    def test_await_is_recognised_as_javascript(self):
        plan = plan_for("""
            const data = await Promise.resolve(3);
            for (const item of await Promise.resolve([1])) { console.log(item, data); }
        """)
        self.assertTrue(plan.runnable, plan.problems)
        self.assertEqual([s.language for s in plan.statements], ["javascript", "javascript"])

    def test_error_after_await_has_the_original_line(self):
        run = run_text("""
            [javascript]
            const value = await Promise.resolve(1);

            missingFunction(value);
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertEqual(run.error.line, 4)
        self.assertIn("missingFunction is not defined", run.error.message)

    def test_rejected_promise_fails_the_block(self):
        run = run_text("""
            [javascript]
            await Promise.reject(new Error("no luck"));
            [python]
            print("never")
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("no luck", run.error.message)
        self.assertEqual(run.stdout, "")

    def test_await_inside_a_plain_function_is_still_an_error(self):
        plan = plan_for("[javascript]\nfunction f() { await g(); }\n")
        self.assertFalse(plan.runnable)

    def test_a_block_that_never_settles_times_out(self):
        run = run_text("[javascript]\nawait new Promise(() => {});\n", timeout=1.0)
        self.assertEqual(run.exit_code, EXIT_TIMEOUT)
        self.assertIn("--timeout 0", run.error.message)


class KeepsRunning(unittest.TestCase):
    def test_a_timer_finishes_after_the_last_block(self):
        run = run_text("""
            setTimeout(() => console.log("timer fired"), 300);
            console.log("block done");
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "block done\ntimer fired\n")
        self.assertEqual(run.outputs[-1][0], "javascript")
        self.assertIsNone(run.still_running_languages)  # too quick to mention

    def test_long_waits_are_announced(self):
        run = run_text('setTimeout(() => console.log("late"), 1600);\n')
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "late\n"))
        self.assertEqual(run.still_running_languages, ["javascript"])

    def test_output_from_another_runtime_keeps_its_own_label(self):
        run = run_text("""
            let ticks = 0;
            const timer = setInterval(() => { ticks += 1; console.log("tick", ticks); if (ticks === 3) clearInterval(timer); }, 100);
            import time
            time.sleep(0.8)
            print("python done")
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        labelled = [(language, text.strip()) for language, _, text in run.outputs]
        self.assertEqual(labelled, [("javascript", "tick 1"), ("javascript", "tick 2"),
                                    ("javascript", "tick 3"), ("python", "python done")])
        self.assertEqual(run.background_count, 3)

    def test_an_error_in_background_work_fails_the_program(self):
        run = run_text("""
            setTimeout(() => { throw new Error("background boom"); }, 200);
            console.log("started");
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("background boom", run.error.message)

    def test_python_threads_keep_the_program_alive(self):
        run = run_text("""
            import threading, time
            def work():
                time.sleep(0.4)
                print("thread finished")
            threading.Thread(target=work).start()
            print("block done")
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "block done\nthread finished\n"))

    def test_python_daemon_threads_do_not(self):
        started = time.monotonic()
        run = run_text("""
            import threading, time
            threading.Thread(target=lambda: time.sleep(30), daemon=True).start()
            print("block done")
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "block done\n"))
        self.assertLess(time.monotonic() - started, 15)

    def test_stop_request_ends_a_running_program(self):
        cancel = threading.Event()
        threading.Timer(1.0, cancel.set).start()
        run = run_text("""
            shared.pid = process.pid;
            setInterval(() => {}, 1000);
            import os
            print(shared["pid"], os.getpid())
        """, cancel=cancel)
        self.assertEqual(run.exit_code, EXIT_INTERRUPTED)
        for pid in run.stdout.split():
            self.assertFalse(pid_alive(int(pid)))

    def test_no_time_limit(self):
        program = "[python]\nimport time\ntime.sleep(2)\nprint('slept')\n"
        self.assertEqual(run_text(program, timeout=1.0).exit_code, EXIT_TIMEOUT)
        run = run_text(program, timeout=0)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "slept\n"))


class Server(unittest.TestCase):
    """A real web server, started through the command line and visited over HTTP."""

    def start(self, program, *extra):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "site.poly"
        path.write_text(poly(program), encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(path), "--control-stdin", *extra],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", env=dict(os.environ, PYTHONPATH=str(SRC)),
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
        return process

    def read_until(self, process, marker):
        lines = []
        while True:
            line = process.stdout.readline()
            if not line:
                self.fail("the program ended early:\n" + "".join(lines) + process.stderr.read())
            lines.append(line)
            if marker in line:
                return line

    def get(self, url):
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, response.read().decode("utf-8")

    def stop(self, process):
        process.stdin.write("stop\n")
        process.stdin.flush()
        code = process.wait(timeout=20)
        return code, process.stdout.read(), process.stderr.read()

    def test_javascript_server_serves_python_data(self):
        process = self.start("""
            import platform
            shared["facts"] = {"language": "Python", "numbers": [n * n for n in range(4)]}

            const http = require("http");
            const server = http.createServer((request, response) => {
              console.log("request for", request.url);
              response.setHeader("Content-Type", "application/json");
              response.end(JSON.stringify(shared.facts));
            });
            server.listen(0, "127.0.0.1", () => console.log("listening on", server.address().port));
        """)
        port = int(self.read_until(process, "listening on").split()[-1])
        status, body = self.get(f"http://127.0.0.1:{port}/facts")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"language": "Python", "numbers": [0, 1, 4, 9]})
        self.assertIn("request for /facts", self.read_until(process, "request for"))
        time.sleep(1.3)  # long enough for the "still running" note
        code, _, stderr = self.stop(process)
        self.assertEqual(code, 130)
        self.assertIn("still running", stderr)
        self.assertIn("stopped", stderr)

    def test_python_server_in_a_thread(self):
        process = self.start("""
            shared.greeting = "hello from JavaScript";

            import threading
            from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    body = shared["greeting"].encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                def log_message(self, *args):
                    print("python served", self.path)
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            threading.Thread(target=server.serve_forever).start()
            print("listening on", server.server_address[1])
        """)
        port = int(self.read_until(process, "listening on").split()[-1])
        self.assertEqual(self.get(f"http://127.0.0.1:{port}/x"), (200, "hello from JavaScript"))
        self.assertIn("python served /x", self.read_until(process, "python served"))
        code, _, _ = self.stop(process)
        self.assertEqual(code, 130)

    def test_blocking_python_server_needs_no_time_limit(self):
        process = self.start("""
            [python]
            from http.server import BaseHTTPRequestHandler, HTTPServer
            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    self.send_response(200)
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"ok")
                def log_message(self, *args):
                    pass
            server = HTTPServer(("127.0.0.1", 0), Handler)
            print("listening on", server.server_address[1], flush=True)
            server.serve_forever()
        """, "--timeout", "0")
        port = int(self.read_until(process, "listening on").split()[-1])
        self.assertEqual(self.get(f"http://127.0.0.1:{port}/"), (200, "ok"))
        code, _, _ = self.stop(process)
        self.assertEqual(code, 130)


class Events(unittest.TestCase):
    def test_background_output_and_serving_events(self):
        result = run_cli("run", "FILE", "--events", text="""
            setTimeout(() => console.log("late"), 1500);
            console.log("now");
        """)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(result.returncode, 0)
        names = [event["event"] for event in events]
        self.assertEqual(names, ["start", "block_start", "output", "block_end", "serving", "output", "end"])
        self.assertEqual(events[4], {"event": "serving", "languages": ["javascript"]})
        late = events[5]
        self.assertEqual((late["index"], late["language"], late["text"]), (None, "javascript", "late\n"))

    def test_text_output_flushes_background_lines(self):
        result = run_cli("run", "FILE", text='setTimeout(() => process.stdout.write("no newline"), 200);\n')
        self.assertEqual((result.returncode, result.stdout), (0, "[javascript] no newline\n"))

    def test_zero_timeout_is_accepted_and_negative_is_not(self):
        ok = run_cli("run", "FILE", "--timeout", "0", text='[python]\nprint("fine")\n')
        self.assertEqual((ok.returncode, ok.stdout), (0, "[python] fine\n"))
        self.assertEqual(run_cli("run", "x.poly", "--timeout", "-1").returncode, 2)


if __name__ == "__main__":
    unittest.main()
