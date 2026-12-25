"""Malformed worker replies, using real scripted worker processes.

Each test writes a tiny worker that misbehaves in one specific way, starts it
through ProcessWorker, and checks that the coordinator rejects the reply with
a clear message instead of trusting it.
"""

import json
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests import helpers  # noqa: F401

from omnic.adapters.base import BlockRequest, WorkerContext
from omnic.errors import ProtocolError, WorkerCrashed
from omnic.procworker import ProcessWorker
from omnic.protocol import decode_line

PRELUDE = """
import json, os, sys
token = os.environ["OMNIC_WORKER_TOKEN"]
def send(obj):
    sys.stdout.write(token + (obj if isinstance(obj, str) else json.dumps(obj)) + "\\n")
    sys.stdout.flush()
def ready():
    send({"event": "ready", "protocol": 1, "runtime": "fake"})
def request():
    return json.loads(sys.stdin.readline())
"""


class ScriptedWorker(unittest.TestCase):
    def start(self, body):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        script = Path(folder.name) / "fake_worker.py"
        script.write_text(PRELUDE + textwrap.dedent(body), encoding="utf-8")
        context = WorkerContext(file="fake.poly", scratch_dir=Path(folder.name))
        worker = ProcessWorker([sys.executable, str(script)], language="Fake", context=context)
        self.addCleanup(worker.close)
        return worker

    def run_one(self, body, timeout=10.0):
        worker = self.start(body)
        self.output = []
        return worker.run_block(
            BlockRequest(code="x", file="fake.poly", line=7, store={"a": 1}),
            timeout, lambda stream, text: self.output.append((stream, text)),
        )

    def test_well_behaved_worker(self):
        result = self.run_one("""
            ready()
            r = request()
            send({"event": "output", "id": r["id"], "stream": "stdout", "text": "hi\\n"})
            send({"event": "result", "id": r["id"], "ok": True, "store": {"a": 2}})
        """)
        self.assertEqual(result.store, {"a": 2})
        self.assertEqual(self.output, [("stdout", "hi\n")])

    def test_invalid_json(self):
        result = self.run_one("""
            ready()
            request()
            send("{not json")
        """)
        self.assertEqual(result.error.kind, "protocol")
        self.assertIn("not valid JSON", result.error.message)

    def test_duplicate_keys(self):
        result = self.run_one("""
            ready()
            r = request()
            send('{"event": "result", "id": 1, "ok": true, "store": {}, "store": {"x": 1}}')
        """)
        self.assertEqual(result.error.kind, "protocol")
        self.assertIn("duplicate key", result.error.message)

    def test_bad_variable_updates_are_rejected_on_both_legs(self):
        for event in (dict(event="call", call=1, target="python", name="f", args=[]),
                      dict(event="returned", call=1, ok=True, value=None)):
            for fields in (dict(names=[]), dict(names={"x": 2}, versions={"x": False}),
                           dict(names={"x": 2}, versions={"y": 1}), dict(same=["x"])):
                with self.subTest(event=event, fields=fields), self.assertRaises(ProtocolError):
                    decode_line(json.dumps(dict(event, **fields)))

    def test_missing_fields(self):
        for reply, expected in [
            ({"event": "result", "id": 1, "ok": True}, "no `store`"),
            ({"event": "result", "id": 1}, "no true/false"),
            ({"event": "result", "ok": True, "store": {}}, "no numeric id"),
            ({"event": "result", "id": 1, "ok": False}, "no `error`"),
            ({"event": "result", "id": 1, "ok": False, "error": {"line": 3}}, "no message"),
            ({"event": "result", "id": 1, "ok": False, "error": {"message": "m", "line": 0}}, "positive"),
            ({"event": "mystery"}, "unknown event"),
            ({"event": "output", "id": 1, "stream": "stdout"}, "no text"),
        ]:
            with self.subTest(reply=reply):
                result = self.run_one(f"""
                    ready()
                    request()
                    send({reply!r})
                """)
                self.assertEqual(result.error.kind, "protocol")
                self.assertIn(expected, result.error.message)

    def test_wrong_block_id(self):
        result = self.run_one("""
            ready()
            request()
            send({"event": "result", "id": 99, "ok": True, "store": {}})
        """)
        self.assertEqual(result.error.kind, "protocol")
        self.assertIn("block 99", result.error.message)

    def test_unsafe_number_in_store_is_rejected_by_the_coordinator(self):
        result = self.run_one("""
            ready()
            r = request()
            send('{"event": "result", "id": 1, "ok": true, "store": {"big": 9007199254740993}}')
        """)
        self.assertEqual(result.error.kind, "shared")
        self.assertIn('shared["big"]', result.error.message)

    def test_nan_is_rejected(self):
        result = self.run_one("""
            ready()
            request()
            send('{"event": "result", "id": 1, "ok": true, "store": {"x": NaN}}')
        """)
        self.assertEqual(result.error.kind, "protocol")

    def test_invalid_utf8(self):
        result = self.run_one("""
            ready()
            request()
            sys.stdout.flush()
            sys.stdout.buffer.write(token.encode() + b'{"event": "\\xff"}\\n')
            sys.stdout.buffer.flush()
        """)
        self.assertEqual(result.error.kind, "protocol")

    def test_valid_worker_error_keeps_its_line(self):
        result = self.run_one("""
            ready()
            r = request()
            send({"event": "result", "id": r["id"], "ok": False,
                  "error": {"message": "Boom: bad", "line": 12,
                            "trace": [{"line": 12, "function": "f"}]}})
        """)
        self.assertEqual((result.error.kind, result.error.line), ("runtime", 12))
        self.assertEqual(result.error.trace[0].function, "f")

    def test_worker_that_dies_mid_block(self):
        result = self.run_one("""
            ready()
            request()
            sys.stderr.write("fatal: out of cheese\\n")
            sys.stderr.flush()
            os._exit(9)
        """)
        self.assertEqual(result.error.kind, "crash")
        self.assertIn("exit code 9", result.error.message)
        self.assertIn("out of cheese", result.error.message)

    def test_worker_that_never_answers_times_out(self):
        result = self.run_one("""
            ready()
            request()
            import time
            time.sleep(60)
        """, timeout=1.0)
        self.assertEqual(result.error.kind, "timeout")

    def test_stray_output_is_passed_through(self):
        result = self.run_one("""
            ready()
            r = request()
            print("stray line without the token", flush=True)
            sys.stdout.write("partial")
            send({"event": "result", "id": r["id"], "ok": True, "store": {}})
        """)
        self.assertTrue(result.ok)
        self.assertEqual("".join(text for _, text in self.output),
                         "stray line without the token\npartial")

    def test_worker_that_fails_to_start(self):
        with self.assertRaises(WorkerCrashed) as caught:
            self.start("""
                sys.stderr.write("cannot start\\n")
                sys.exit(4)
            """)
        self.assertIn("exit code 4", str(caught.exception))
        self.assertIn("cannot start", str(caught.exception))

    def test_wrong_protocol_version_is_refused(self):
        with self.assertRaises(ProtocolError):
            self.start("""
                send({"event": "ready", "protocol": 99})
                import time
                time.sleep(5)
            """)

    def test_missing_program(self):
        context = WorkerContext(file="fake.poly", scratch_dir=Path("."))
        with self.assertRaises(WorkerCrashed):
            ProcessWorker(["definitely-not-a-program-xyz"], language="Fake", context=context)


class DecodeLine(unittest.TestCase):
    def test_extra_fields_are_ignored(self):
        event = decode_line('{"event": "result", "id": 1, "ok": true, "store": {}, "extra": 5}')
        self.assertEqual(event["store"], {})

    def test_deep_nesting_is_rejected_not_crashed(self):
        with self.assertRaises(ProtocolError):
            decode_line('{"event": "result", "id": 1, "ok": true, "store": ' + "[" * 100000 + "]" * 100000 + "}")


if __name__ == "__main__":
    unittest.main()
