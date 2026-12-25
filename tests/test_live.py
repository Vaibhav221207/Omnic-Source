"""Live handles: an object stays in its own language and the other one uses it.

`live(thing)` makes a handle. Reading, changing and calling it from another
language goes back to the runtime that owns the object, so both languages see
the same object, not copies. Only Python and JavaScript, and only the standard
library: `sqlite3` stands in for a real library with hidden state.
"""

import importlib.util
from concurrent.futures import ThreadPoolExecutor
import sys
import unittest

from unittest import mock

from tests.helpers import run_text
from tests import test_calls

from omnic.adapters.base import Links

from omnic.errors import EXIT_BLOCK_FAILED, EXIT_OK, SharedValueError
from omnic.shared import validate_value


class LiveObjects(unittest.TestCase):
    def test_javascript_changes_a_python_object_and_python_sees_it(self):
        run = run_text("""
            [python]
            class Counter:
                def __init__(self):
                    self.count = 0
                def bump(self, n):
                    self.count += n
                    return self.count
            counter = Counter()
            shared["counter"] = live(counter)

            [javascript]
            const c = shared.counter;
            console.log(await c.bump(5));
            c.count = 100;
            console.log(await c.count);

            [python]
            print(counter.count)
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "5\n100\n100\n"), run.failures)

    def test_python_changes_a_javascript_object_and_javascript_sees_it(self):
        run = run_text("""
            [javascript]
            const tally = { total: 0, add(n) { this.total += n; return this.total; } };
            shared.tally = live(tally);

            [python]
            t = shared["tally"]
            print(t.add(4))
            t.total = 50
            print(t.total)

            [javascript]
            console.log(tally.total);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "4\n50\n50\n"), run.failures)

    def test_a_handle_that_comes_back_is_the_original_object(self):
        run = run_text("""
            [python]
            class Thing:
                pass
            thing = Thing()
            def same(x):
                return x is thing
            shared["thing"] = live(thing)

            [javascript]
            console.log(await python.same(shared.thing));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "true\n"), run.failures)

    def test_a_javascript_handle_that_comes_back_is_the_original_object(self):
        run = run_text("""
            [javascript]
            const box = { label: "mine" };
            function same(x) { return x === box; }
            shared.box = live(box);

            [python]
            print(javascript.same(shared["box"]), shared["box"] is shared["box"])
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "True True\n"), run.failures)

    def test_a_function_can_return_a_handle(self):
        run = run_text("""
            [python]
            class Counter:
                def __init__(self):
                    self.n = 0
                def up(self):
                    self.n += 1
                    return self.n
            def make():
                return live(Counter())

            [javascript]
            const c = await python.make();
            await c.up();
            console.log(await c.up());
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "2\n"), run.failures)

    def test_a_live_list_changes_in_place_and_value_takes_a_copy(self):
        run = run_text("""
            [python]
            items = [1, 2]
            shared["items"] = live(items)

            [javascript]
            await shared.items.append(3);
            console.log(JSON.stringify(await live.value(shared.items)));

            [python]
            print(items)
            print(live.value(shared["items"]))
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "[1,2,3]\n[1, 2, 3]\n[1, 2, 3]\n"), run.failures)


class LibraryWithHiddenState(unittest.TestCase):
    def test_javascript_drives_a_python_sqlite_connection(self):
        # sqlite3 refuses to be used from another thread than the one that
        # made the connection, so Python must serve handles on its main thread.
        run = run_text("""
            [python]
            import sqlite3
            conn = sqlite3.connect(":memory:")
            shared["db"] = live(conn)

            [javascript]
            const db = shared.db;
            await db.execute("create table t (a integer, b text)");
            await db.execute("insert into t values (?, ?)", [1, "x"]);
            await db.execute("insert into t values (?, ?)", [2, "y"]);
            const cursor = await db.execute("select a, b from t order by a");
            console.log(JSON.stringify(await cursor.fetchall()));

            [python]
            print(conn.execute("select count(*) from t").fetchone()[0])
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, '[[1,"x"],[2,"y"]]\n2\n'), run.failures)


def installed(module):
    return importlib.util.find_spec(module) is not None


class LibraryMatrix(unittest.TestCase):
    """Real libraries driven from the other language through handles."""

    @unittest.skipUnless(installed("numpy"), "numpy is not installed")
    def test_javascript_uses_a_numpy_array(self):
        run = run_text("""
            [python]
            import numpy
            values = numpy.array([1, 2, 3, 4])
            shared["values"] = live(values)

            [javascript]
            const v = shared.values;
            console.log(await v.sum(), JSON.stringify(await v.tolist()));
            await v.fill(7);

            [python]
            print(values.tolist(), shared["values"] is values)
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "10 [1,2,3,4]\n[7, 7, 7, 7] True\n"), run.failures)

    @unittest.skipUnless(installed("pandas"), "pandas is not installed")
    def test_javascript_changes_a_pandas_table(self):
        run = run_text("""
            [python]
            import pandas
            table = pandas.DataFrame({"a": [1, 2], "b": [3, 4]})
            shared["table"] = live(table)

            [javascript]
            const t = shared.table;
            await t.insert(2, "c", [5, 6]);
            const totals = await t.sum();
            console.log(JSON.stringify(await totals.to_dict()));

            [python]
            print(list(table.columns))
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, '{"a":3,"b":7,"c":11}\n[\'a\', \'b\', \'c\']\n'),
                         run.failures)

    @unittest.skipUnless(installed("requests"), "requests is not installed")
    def test_javascript_keeps_a_requests_session_with_cookies(self):
        # The session's cookies are hidden state that a copy would lose.
        run = run_text("""
            [python]
            import http.server, threading, requests

            class Site(http.server.BaseHTTPRequestHandler):
                def do_GET(self):
                    self.send_response(200)
                    if self.path == "/login":
                        self.send_header("Set-Cookie", "user=ada; Path=/")
                    self.end_headers()
                    self.wfile.write((self.headers.get("Cookie") or "no cookie").encode())
                def log_message(self, *args):
                    pass

            server = http.server.HTTPServer(("127.0.0.1", 0), Site)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            shared["base"] = "http://127.0.0.1:%d" % server.server_port
            shared["session"] = live(requests.Session())

            [javascript]
            const s = shared.session;
            await s.get(shared.base + "/login");
            const page = await s.get(shared.base + "/page");
            console.log(await page.text, await page.status_code);

            [python]
            server.shutdown()
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "user=ada 200\n"), run.failures)

    def test_python_uses_a_node_hash(self):
        # A built-in Node.js library object with hidden state; update() returns the object itself.
        run = run_text("""
            [javascript]
            const crypto = require("crypto");
            shared.hash = live(crypto.createHash("sha256"));

            [python]
            import hashlib
            h = shared["hash"]
            print(h.update("ab") is h)
            h.update("c")
            print(h.digest("hex") == hashlib.sha256(b"abc").hexdigest())
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "True\nTrue\n"), run.failures)

    @unittest.skipUnless(sys.platform == "win32", "the hang happens on Windows")
    def test_a_library_may_look_at_standard_input_while_omnic_waits(self):
        # Loading numpy asks Windows about standard input. That question
        # waited for ever while the worker read its requests from there.
        run = run_text("""
            [python]
            import ctypes, threading
            kernel32 = ctypes.windll.kernel32
            kernel32.GetStdHandle.restype = ctypes.c_void_p
            kernel32.GetFileInformationByHandle.argtypes = [ctypes.c_void_p, ctypes.c_char_p]
            details = ctypes.create_string_buffer(64)
            asking = threading.Thread(
                target=lambda: kernel32.GetFileInformationByHandle(kernel32.GetStdHandle(-10), details), daemon=True)
            asking.start()
            asking.join(5)
            print("answered" if not asking.is_alive() else "still waiting")
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "answered\n"), run.failures)

    @unittest.skipUnless(installed("numpy"), "numpy is not installed")
    def test_library_numbers_keep_their_type_when_nothing_changed_them(self):
        run = run_text("""
            [python]
            import numpy
            shared["whole"] = numpy.int64(5)
            shared["part"] = numpy.float32(0.5)

            [javascript]
            console.log(shared.whole + shared.part);

            [python]
            print(type(shared["whole"]).__name__, type(shared["part"]).__name__)
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "5.5\nint64 float32\n"), run.failures)

    def test_library_numbers_are_shared_only_when_exact(self):
        run = run_text("""
            [python]
            from fractions import Fraction
            shared["half"] = Fraction(1, 2)
            shared["third"] = Fraction(1, 3)
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("third", run.error.message)
        self.assertIn("exactly", run.error.message)


class Reentrancy(unittest.TestCase):
    def test_python_sorts_with_a_javascript_key_that_calls_back_into_python(self):
        run = run_text("""
            [python]
            def negate(x):
                return -x
            shared["negate"] = live(negate)

            [javascript]
            shared.key = live(async (x) => await shared.negate(x));

            [python]
            print(sorted([3, 1, 2], key=shared["key"]))
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "[3, 2, 1]\n"), run.failures)

    def test_many_handle_calls_at_once(self):
        run = run_text("""
            [python]
            class Acc:
                def __init__(self):
                    self.total = 0
                def add(self, n):
                    self.total += n
                    return self.total
            acc = Acc()
            shared["acc"] = live(acc)

            [javascript]
            await Promise.all([...Array(30).keys()].map((n) => shared.acc.add(n)));
            console.log(await shared.acc.total);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "435\n"), run.failures)


class Errors(unittest.TestCase):
    def test_an_error_inside_a_handle_names_the_program_line(self):
        run = run_text("""
            [python]
            class Box:
                def boom(self):
                    raise ValueError("bad")
            shared["box"] = live(Box())

            [javascript]
            try { await shared.box.boom(); } catch (e) { console.log(e.message); }
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertIn("line 4", run.stdout)
        self.assertIn("ValueError: bad", run.stdout)

    def test_a_missing_member_is_a_clear_error(self):
        run = run_text("""
            [python]
            shared["box"] = live(object())

            [javascript]
            try { await shared.box.nothing(); } catch (e) { console.log(e.message); }
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertIn("nothing", run.stdout)

    def test_a_dictionary_that_looks_like_a_handle_is_refused(self):
        run = run_text("""
            [python]
            shared["x"] = {"$omnic_handle": 1, "owner": "python"}
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("$omnic_handle", run.error.message)

    def test_javascript_refuses_an_object_that_looks_like_a_handle(self):
        run = run_text("""
            [javascript]
            shared.x = { "$omnic_handle": 1, owner: "javascript" };
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("$omnic_handle", run.error.message)


class CheckingHandles(unittest.TestCase):
    def test_the_coordinator_checks_the_shape_of_a_handle(self):
        validate_value({"$omnic_handle": 3, "owner": "python"}, "x")  # well formed
        for bad in (
            {"$omnic_handle": "3", "owner": "python"},
            {"$omnic_handle": 3},
            {"$omnic_handle": 3, "owner": "python", "extra": 1},
            {"$omnic_handle": True, "owner": "python"},
            {"$omnic_handle": -1, "owner": "python"},
        ):
            with self.assertRaises(SharedValueError, msg=repr(bad)):
                validate_value(bad, "x")


class WithoutTheDirectChannel:
    """The same tests with every use going through Omnic, as on other systems."""

    def setUp(self):
        patch = mock.patch.object(Links, "for_this_run", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)


class LiveObjectsThroughOmnic(WithoutTheDirectChannel, LiveObjects):
    pass


class LibraryThroughOmnic(WithoutTheDirectChannel, LibraryWithHiddenState):
    pass


class ReentrancyThroughOmnic(WithoutTheDirectChannel, Reentrancy):
    pass


class ErrorsThroughOmnic(WithoutTheDirectChannel, Errors):
    pass


class LibraryMatrixThroughOmnic(WithoutTheDirectChannel, LibraryMatrix):
    pass


class ServedOnTheMainThread(unittest.TestCase):
    def test_a_use_made_before_a_block_is_done_before_it(self):
        # Nobody waits for the change; the next Python block must still see it.
        run = run_text("""
            [python]
            class Box:
                pass
            box = Box()
            box.n = 1
            shared["box"] = live(box)

            [javascript]
            shared.box.n = 2;

            [python]
            print(box.n)
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "2\n"), run.failures)

    def test_a_method_read_without_calling_it_can_be_called_later(self):
        run = run_text("""
            [python]
            class Greeter:
                def hello(self, name):
                    return "hello " + name
            shared["g"] = live(Greeter())

            [javascript]
            const hello = await shared.g.hello;
            console.log(await hello("Ada"));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "hello Ada\n"), run.failures)

    def test_the_coordinator_refuses_a_use_with_a_bad_handle(self):
        from omnic.errors import ProtocolError
        from omnic.protocol import decode_line

        good = {"event": "call", "call": 1, "target": "python", "name": "x", "args": [],
                "handle": {"$omnic_handle": 1, "owner": "python"}, "use": "get"}
        import json
        decode_line(json.dumps(good))
        for change in ({"use": "delete"}, {"handle": {"$omnic_handle": 1, "owner": "javascript"}},
                       {"use": "set"}, {"name": "", "use": "get"}):
            with self.assertRaises(ProtocolError, msg=change):
                decode_line(json.dumps(dict(good, **change)))


class ServedOnTheMainThreadThroughOmnic(WithoutTheDirectChannel, ServedOnTheMainThread):
    pass


class LiveSharingUnderLoad(unittest.TestCase):
    """Row 8: a web server in one language and a live object in the other."""

    # Borrow the server helpers; importing the module (not the class) keeps
    # unittest from running CallsWhileServing's own tests here a second time.
    _from = test_calls.CallsWhileServing
    serve, get, stop = _from.serve, _from.get, _from.stop

    def many(self, port, path, count):
        with ThreadPoolExecutor(max_workers=20) as pool:
            return list(pool.map(lambda _: self.get(port, path), range(count)))

    def test_a_javascript_server_changes_a_python_object_for_every_request(self):
        process, port = self.serve("""
            [python]
            class Counter:
                def __init__(self):
                    self.n = 0
                def bump(self):
                    self.n += 1
                    return self.n
            counter = Counter()
            shared["counter"] = live(counter)

            [javascript]
            const http = require("http");
            const server = http.createServer(async (request, response) => {
              const counter = shared.counter;
              response.end(String(request.url === "/total" ? await counter.n : await counter.bump()));
            });
            server.listen(0, "127.0.0.1", () => console.log("port", server.address().port));
        """)
        answers = self.many(port, "/bump", 200)
        # Each request saw its own count: no change was lost or seen twice.
        self.assertEqual(sorted(map(int, answers)), list(range(1, 201)))
        self.assertEqual(self.get(port, "/total"), "200")
        self.assertEqual(self.stop(process), 130)

    def test_a_python_server_changes_a_javascript_object_for_every_request(self):
        process, port = self.serve("""
            [javascript]
            const tally = { n: 0, add() { this.n += 1; return this.n; } };
            shared.tally = live(tally);

            [python]
            import threading
            from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
            tally = shared["tally"]
            class Handler(BaseHTTPRequestHandler):
                def do_GET(self):
                    body = str(tally.n if self.path == "/total" else tally.add()).encode()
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
        answers = self.many(port, "/add", 200)
        self.assertEqual(sorted(map(int, answers)), list(range(1, 201)))
        self.assertEqual(self.get(port, "/total"), "200")
        self.assertEqual(self.stop(process), 130)


if __name__ == "__main__":
    unittest.main()
