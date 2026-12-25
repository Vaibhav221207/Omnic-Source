"""The direct channel: calls that go from one runtime to the other, not through Omnic."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import SRC, poly, run_text

from omnic.adapters.base import Links
from omnic.engine import _Hub
from omnic.errors import EXIT_INTERNAL, EXIT_OK, EXIT_TIMEOUT

PYTHON_WORKER = SRC / "omnic" / "adapters" / "workers" / "python_worker.py"

BOTH_WAYS = """
    [javascript]
    function twice(n) { return n * 2; }

    [python]
    import threading, time
    time.sleep(0.5)  # time to connect
    def one_more_twice(n):
        return javascript.twice(n + 1)
    print(javascript.twice(4))

    [javascript]
    console.log(await python.one_more_twice(4));

    [python]
    def later():
        time.sleep(0.5)  # after the last block, JavaScript now idle
        print("later", javascript.twice(21))
    threading.Thread(target=later).start()
"""


def through_omnic():
    """Watch the calls that Omnic itself passes on."""
    return mock.patch.object(_Hub, "_call", autospec=True, side_effect=_Hub._call)


@unittest.skipUnless(sys.platform == "win32", "the direct channel is only used on Windows")
class DirectChannel(unittest.TestCase):
    def test_connected_runtimes_call_each_other_directly(self):
        # Python calling JavaScript (before JavaScript ever called Python), a
        # call inside a call, and a call after the last block.
        with through_omnic() as relayed:
            run = run_text(BOTH_WAYS)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "8\n10\nlater 42\n")
        self.assertEqual(relayed.call_count, 0)

    def test_direct_calls_can_pause_call_back_and_leave_work_for_the_next_block(self):
        with through_omnic() as relayed:
            run = run_text("""
                [javascript]
                function echo(n) { return n; }

                [python]
                import threading, time
                time.sleep(0.5)  # let the direct link connect
                items = []
                def record(n):
                    assert threading.current_thread() is threading.main_thread()
                    items.append(javascript.echo(n) if n == 8 else n)

                [javascript]
                for (let i = 0; i < 16; ++i) await python.record(i);
                await new Promise(resolve => setTimeout(resolve, 40));
                for (let i = 16; i < 32; ++i) python.record(i);

                [python]
                print(items == list(range(32)))
            """, timeout=15)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "True\n"), run.failures)
        self.assertEqual(relayed.call_count, 0)

    def test_without_a_channel_calls_go_through_omnic(self):
        with mock.patch.object(Links, "for_this_run", return_value=None), through_omnic() as relayed:
            run = run_text(BOTH_WAYS)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "8\n10\nlater 42\n")
        self.assertEqual(relayed.call_count, 4)

    def test_a_runtime_that_dies_fails_the_waiting_call(self):
        with through_omnic() as relayed:
            run = run_text("""
                [javascript]
                function die() { process.kill(process.pid, "SIGKILL"); return new Promise(() => {}); }

                [python]
                import time
                time.sleep(0.5)
                try:
                    javascript.die()
                except Exception as problem:
                    print(problem)
            """, timeout=30)
        self.assertEqual(relayed.call_count, 0)
        self.assertEqual(run.exit_code, EXIT_INTERNAL, run.failures)
        self.assertIn("`javascript.die` did not finish: its runtime stopped.", run.stdout)

    def test_a_runtime_that_never_answers_is_stopped_by_the_time_limit(self):
        # A separate process, so that a freeze fails this test instead of hanging.
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "deaf.poly"
        path.write_text(poly("""
            [javascript]
            function take(text) { return 1; }

            [python]
            import time
            time.sleep(0.5)
            javascript.take("ready")

            [javascript]
            setTimeout(() => { while (true) {} }, 0);

            [python]
            time.sleep(0.5)
            javascript.take("z" * 2000000)
        """), encoding="utf-8")
        done = subprocess.run(
            [sys.executable, "-m", "omnic", "run", str(path), "--timeout", "5"],
            capture_output=True, text=True, timeout=60, env=dict(os.environ, PYTHONPATH=str(SRC)),
        )
        self.assertEqual(done.returncode, EXIT_TIMEOUT, done.stderr)


@unittest.skipUnless(sys.platform == "win32", "the direct channel is only used on Windows")
class Greeting(unittest.TestCase):
    """The Python worker listens; only a caller with the run's secret gets in."""

    def test_a_wrong_secret_is_turned_away(self):
        from multiprocessing.connection import Client

        links = Links.for_this_run()
        address = links.address("python")
        worker = subprocess.Popen(
            [sys.executable, str(PYTHON_WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            env=dict(os.environ, OMNIC_WORKER_TOKEN="T", OMNIC_LINK_ADDRESS=address,
                     OMNIC_LINK_SECRET=links.secret),
        )

        def tidy():
            if worker.poll() is None:
                worker.kill()
            worker.wait()
            worker.stdin.close()
            worker.stdout.close()

        self.addCleanup(tidy)
        ready = json.loads(worker.stdout.readline()[1:])
        self.assertTrue(ready["link"])

        call = b'{"op": "call", "call": 1, "name": "nothing", "args": [], "seen": 0}\n'
        for greeting in (b"wrong javascript\n", b"\n", links.secret.encode() + b"\n"):
            with Client(address, "AF_PIPE") as stranger:
                stranger.send_bytes(greeting)
                self.assertTrue(stranger.poll(10), greeting)
                with self.assertRaises((EOFError, OSError), msg=greeting):
                    stranger.recv_bytes()
        with Client(address, "AF_PIPE") as friend:
            friend.send_bytes(links.secret.encode() + b" javascript\n")
            self.assertTrue(friend.poll(10))
            self.assertEqual(json.loads(friend.recv_bytes()), {"op": "welcome", "seen": 0})
            friend.send_bytes(call)
            self.assertTrue(friend.poll(10))
            self.assertIn("no function named `nothing`", json.loads(friend.recv_bytes())["error"]["message"])

            # One write can end partway through a character. The next can
            # complete that line and carry a second call in the same chunk.
            snow = call.replace(b"nothing", b"snow").replace(b"[]", b'["\xe2\x98\x83"]')
            split = snow.index(b"\xe2") + 1
            friend.send_bytes(snow[:split])
            friend.send_bytes(snow[split:] + call.replace(b'"call": 1', b'"call": 2'))
            for number, name in [(1, "snow"), (2, "nothing")]:
                self.assertTrue(friend.poll(10))
                reply = json.loads(friend.recv_bytes())
                self.assertEqual(reply["call"], number)
                self.assertIn(name, reply["error"]["message"])


if __name__ == "__main__":
    unittest.main()
