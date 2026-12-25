"""Calling functions across languages: `python.name(...)` and `javascript.name(...)`."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

from tests.helpers import SRC, plan_for, poly, run_text

from omnic.errors import EXIT_BLOCK_FAILED, EXIT_INTERNAL, EXIT_OK, EXIT_TIMEOUT


class Calls(unittest.TestCase):
    def test_both_directions_with_nested_values(self):
        run = run_text("""
            def describe(order):
                return {"items": len(order["lines"]), "total": sum(l["price"] for l in order["lines"]),
                        "tags": [order["name"].upper(), None, True]}

            function label(amount, currency) { return `${currency} ${amount.toFixed(2)}`; }

            const summary = await python.describe({ name: "ada", lines: [{ price: 2.5 }, { price: 4 }] });
            console.log(JSON.stringify(summary));

            print(javascript.label(6.5, "EUR"))
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, '{"items":2,"total":6.5,"tags":["ADA",null,true]}\nEUR 6.50\n')

    def test_calls_can_nest(self):
        run = run_text("""
            function double(n) { return n * 2; }

            def plus_one_doubled(n):
                return javascript.double(n + 1)

            console.log(await python.plus_one_doubled(4));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "10\n"), run.failures)

    def test_async_and_arrow_functions_and_no_return_value(self):
        run = run_text("""
            const later = async (n) => { await new Promise((done) => setTimeout(done, 30)); return n + 1; };
            let calls = 0;
            const note = () => { calls += 1; };
            shared.ready = true;

            print(javascript.later(41), javascript.note())
            console.log(calls);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "42 None\n1\n"), run.failures)

    def test_many_calls_at_once(self):
        run = run_text("""
            def square(n):
                return n * n

            const answers = await Promise.all([...Array(25).keys()].map((n) => python.square(n)));
            console.log(answers.reduce((a, b) => a + b, 0));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "4900\n"), run.failures)

    def test_slow_calls_run_one_at_a_time_in_arrival_order(self):
        run = run_text("""
            [python]
            import time
            events = []
            def work(n):
                events.append("start" + str(n))
                time.sleep(0.1 if n == 1 else 0.02)
                events.append("end" + str(n))
                return n * 10

            [javascript]
            console.log((await Promise.all([python.work(1), python.work(2)])).join(","));

            [python]
            print(*events)
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "10,20\nstart1 end1 start2 end2\n")

    def test_output_inside_a_call_keeps_the_callee_label(self):
        run = run_text("""
            def loud(text):
                print("python saw", text)
                return text.upper()

            console.log("result", await python.loud("hi"));
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual([(language, text) for language, _, text in run.outputs],
                         [("python", "python saw hi\n"), ("javascript", "result HI\n")])


class CallTraffic(unittest.TestCase):
    """Many messages at once. Calls are passed on by the threads that read the
    runtimes' output, so these guard against freezing, reordering and calls
    left without an answer."""

    def test_a_burst_of_refused_calls_does_not_freeze(self):
        # JavaScript sends all of this before it reads a single answer.
        run = run_text("""
            [javascript]
            for (let i = 0; i < 2000; i++) {
              console.log("x".repeat(300));
              python.early().catch(() => {});
            }

            [python]
            def early():
                return 1
        """, timeout=30)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout.count("\n"), 2000)

    def test_a_burst_of_large_calls_does_not_freeze(self):
        run = run_text("""
            def swell(text):
                return text * 4

            const text = "x".repeat(5000);
            const waiting = [];
            for (let i = 0; i < 400; i++) {
              console.log("y".repeat(300));
              waiting.push(python.swell(text));
            }
            const answers = await Promise.all(waiting);
            console.log(answers.reduce((sum, answer) => sum + answer.length, 0));

            import threading
            def count(text):
                return len(javascript.echo(text))

            [javascript]
            function echo(text) { return text; }

            [python]
            threads = [threading.Thread(target=count, args=("z" * 50000,)) for _ in range(40)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            print("done")
        """, timeout=60)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertTrue(run.stdout.endswith("8000000\ndone\n"), run.stdout[-200:])

    def test_printed_order_is_kept_around_calls(self):
        run = run_text("""
            [python]
            def from_javascript(i):
                print("python", i)

            [javascript]
            function fromPython(i) { console.log("javascript", i); }
            for (let i = 0; i < 300; i++) {
              console.log("javascript", i);
              await python.from_javascript(i);
            }

            [python]
            for i in range(300):
                print("python", i)
                javascript.fromPython(i)
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        first = [f"{name} {i}" for i in range(300) for name in ("javascript", "python")]
        second = [f"{name} {i}" for i in range(300) for name in ("python", "javascript")]
        self.assertEqual(run.stdout.splitlines(), first + second)

    def test_calls_nobody_awaited_arrive_before_the_next_block(self):
        # Large enough that they are still being sent when JavaScript's block
        # ends. The short sleep lets calls that arrived finish running.
        run = run_text("""
            [python]
            seen = []
            def add(numbers):
                seen.append(len(numbers))

            [javascript]
            await python.add([]);
            await new Promise((done) => setTimeout(done, 300));  // let the programs connect
            await python.add([]);
            const big = Array.from({ length: 50000 }, (_, i) => i);
            for (let i = 0; i < 40; i++) python.add(big);

            [python]
            import time
            time.sleep(0.05)
            print(len(seen))
        """, timeout=60)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "42\n")

    def test_a_runtime_that_stops_reading_cannot_freeze_omnic(self):
        # JavaScript spins for ever while Python fills its input with calls. A
        # separate process, so that a freeze fails this test instead of hanging.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "deaf.poly"
        path.write_text(poly("""
            [javascript]
            function take(text) { return 1; }
            setTimeout(() => { while (true) {} }, 50);

            [python]
            import threading, time
            time.sleep(0.3)
            for i in range(40):
                threading.Thread(target=javascript.take, args=("z" * 100000,), daemon=True).start()
            time.sleep(0.5)
        """), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, "-m", "omnic", "run", str(path), "--timeout", "5"],
            capture_output=True, text=True, timeout=60, env=dict(os.environ, PYTHONPATH=str(SRC)),
        )
        self.assertEqual(done.returncode, EXIT_TIMEOUT, done.stderr)

    def test_a_runtime_that_dies_leaves_no_call_waiting(self):
        run = run_text("""
            [python]
            import os
            def step(i):
                if i == 100:
                    os._exit(3)
                return i

            [javascript]
            const calls = [];
            for (let i = 0; i < 600; i++) {
              calls.push(python.step(i).catch(() => null));  // handled at once
              if (i % 50 === 49) await new Promise((next) => setImmediate(next));
            }
            const results = await Promise.all(calls);
            console.log("answered", results.length);
        """, timeout=30)
        self.assertEqual(run.exit_code, EXIT_INTERNAL, run.failures)
        self.assertIn("exit code 3", run.error.message)
        self.assertIn("answered 600", run.stdout)


class CallValueChecks(unittest.TestCase):
    """Each program refuses a bad value itself, before sending it: on the direct
    channel nothing else looks at it. One value for each rule in shared.py."""

    def test_both_programs_refuse_what_omnic_refuses(self):
        run = run_text(r"""
            [python]
            def py_take(value):
                return 1

            [javascript]
            function js_take(value) { return 1; }
            const jsDeep = []; let tip = jsDeep;
            for (let i = 0; i < 70; i++) { const inner = []; tip.push(inner); tip = inner; }
            const jsCircle = []; jsCircle.push(jsCircle);
            const jsRows = { text: "\ud800", key: { "\ud800": 1 }, whole: 2 ** 53, huge: 1e300,
              nan: NaN, infinite: Infinity, deep: jsDeep, circle: jsCircle, kind: new Map() };
            for (const [name, value] of Object.entries(jsRows)) {
              try { await python.py_take(value); console.log(name, "ACCEPTED"); }
              catch (refusal) { console.log(name, refusal.constructor.name); }
            }

            [python]
            class Twin(str):
                __hash__ = object.__hash__
                def __eq__(self, other):
                    return self is other
            py_deep = []
            for _ in range(70):
                py_deep = [py_deep]
            py_circle = []
            py_circle.append(py_circle)
            py_rows = {"text": "\ud800", "key": {"\ud800": 1}, "whole": 2**53, "huge": 1e300,
                       "nan": float("nan"), "infinite": float("inf"), "deep": py_deep,
                       "circle": py_circle, "number key": {1: 2}, "kind": {1, 2},
                       "twin keys": {Twin("a"): 1, Twin("a"): 2}}
            for label, item in py_rows.items():
                try:
                    javascript.js_take(item)
                    print(label, "ACCEPTED")
                except Exception as problem:
                    print(label, type(problem).__name__)
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        # SharedError is each program's own check. A refusal by Omnic itself
        # would arrive as a plain Error or a PeerError.
        from_javascript = ["text", "key", "whole", "huge", "nan", "infinite", "deep", "circle", "kind"]
        from_python = from_javascript[:-1] + ["number key", "kind", "twin keys"]
        self.assertEqual(run.stdout.splitlines(),
                         [f"{name} SharedError" for name in from_javascript + from_python])

    def test_bad_return_values_are_refused(self):
        run = run_text(r"""
            [python]
            def py_give():
                return {"\ud800": 1}

            [javascript]
            function js_give() { return { "\ud800": 1 }; }
            await new Promise((done) => setTimeout(done, 500));  // let the programs connect
            try { await python.py_give(); } catch (refusal) { console.log(refusal.message); }

            [python]
            import time
            time.sleep(0.5)
            try:
                javascript.js_give()
            except Exception as problem:
                print(problem)
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout.splitlines(), [
            "the value returned by python.py_give has a key that is not valid Unicode.",
            "the value returned by javascript.js_give has a key that is not valid Unicode.",
        ])


class CallErrors(unittest.TestCase):
    def test_python_error_reaches_javascript_with_its_line(self):
        run = run_text("""
            def risky(n):
                return 10 / n

            const value = await python.risky(0);
            print("never")
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        language, error = run.failures[0]
        self.assertEqual((language, error.line), ("javascript", 4))
        self.assertIn("python.risky failed (line 2): ZeroDivisionError", error.message)
        self.assertEqual(run.stdout, "")

    def test_javascript_error_reaches_python_and_can_be_caught(self):
        run = run_text("""
            function strict(value) {
              if (value < 0) throw new RangeError("negative");
              return value;
            }

            try:
                javascript.strict(-1)
            except Exception as error:
                print("caught:", error)
            print(javascript.strict(3))
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "caught: javascript.strict failed (line 2): RangeError: negative\n3\n")

    def test_unknown_function(self):
        run = run_text("""
            def here():
                return 1
            await python.nowhere();
        """)
        self.assertIn("Python has no function named `nowhere`", run.error.message)
        run = run_text("""
            function here() {}
            javascript.nowhere()
        """)
        self.assertIn("JavaScript has no function named `nowhere`", run.error.message)

    def test_target_language_has_not_run_yet(self):
        run = run_text("""
            await python.anything(1);
            def anything(n):
                return n
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("no Python code has run", run.error.message)

    def test_values_that_cannot_cross(self):
        run = run_text("""
            function take(value) { return 1; }
            javascript.take({1, 2})
        """)
        self.assertIn("argument 1 of javascript.take is a set", run.error.message)
        run = run_text("""
            def take(value):
                return {1, 2}
            await python.take(1);
        """)
        self.assertIn("the value returned by python.take is a set", run.error.message)
        run = run_text("""
            def take(value):
                return 1
            await python.take(new Map());
        """)
        self.assertIn("argument 1 of python.take is a Map object", run.error.message)
        run = run_text("""
            function give() { return () => 1; }
            javascript.give()
        """)
        self.assertIn("the value returned by javascript.give is a function", run.error.message)

    def test_a_call_that_never_answers_is_stopped_by_the_time_limit(self):
        run = run_text("""
            function never() { return new Promise(() => {}); }
            javascript.never()
        """, timeout=1.5)
        self.assertEqual(run.exit_code, EXIT_TIMEOUT)


class CallDetection(unittest.TestCase):
    def test_the_other_language_is_a_known_name(self):
        plan = plan_for("""
            function render(n) { return "<b>" + n + "</b>"; }
            def count():
                return 3
            shared["label"] = javascript.render(3)
            shared.count = python.count(1)
        """)
        choices = [(s.language, s.method) for s in plan.statements]
        self.assertEqual(choices[2], ("python", "names"))
        self.assertEqual(choices[3], ("javascript", "names"))


class CallsWhileServing(unittest.TestCase):
    """Functions called for each web request, after the last block has run."""

    def serve(self, program):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "site.poly"
        path.write_text(poly(program), encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(path), "--control-stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", env=dict(os.environ, PYTHONPATH=str(SRC)),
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
        while True:
            line = process.stdout.readline()
            if not line:
                self.fail("program ended early: " + process.stderr.read())
            if "port" in line:
                return process, int(line.split()[-1])

    def get(self, port, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=10) as response:
            return response.read().decode("utf-8")

    def stop(self, process):
        process.stdin.write("stop\n")
        process.stdin.flush()
        return process.wait(timeout=20)

    def test_javascript_server_calls_python_for_each_request(self):
        process, port = self.serve("""
            stock = {"pen": 12, "book": 3}
            def lookup(name):
                return {"name": name, "left": stock.get(name, 0), "known": name in stock}

            const http = require("http");
            const server = http.createServer(async (request, response) => {
              const answer = await python.lookup(request.url.slice(1));
              response.end(JSON.stringify(answer));
            });
            server.listen(0, "127.0.0.1", () => console.log("port", server.address().port));
        """)
        self.assertEqual(json.loads(self.get(port, "/pen")), {"name": "pen", "left": 12, "known": True})
        self.assertEqual(json.loads(self.get(port, "/owl")), {"name": "owl", "left": 0, "known": False})
        self.assertEqual(self.stop(process), 130)

    def test_python_server_calls_javascript_for_each_request(self):
        process, port = self.serve("""
            function decorate(path) { return `<h1>${path.toUpperCase()}</h1>`; }

            import threading
            from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    body = javascript.decorate(self.path).encode()
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                def log_message(self, *args):
                    pass
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            threading.Thread(target=server.serve_forever).start()
            print("port", server.server_address[1])
        """)
        self.assertEqual(self.get(port, "/about"), "<h1>/ABOUT</h1>")
        self.assertEqual(self.get(port, "/x"), "<h1>/X</h1>")
        self.assertEqual(self.stop(process), 130)


if __name__ == "__main__":
    unittest.main()
