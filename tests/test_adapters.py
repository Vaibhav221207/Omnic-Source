"""Each shipped adapter, tested through the adapter interface.

The same checks run for Python and JavaScript: runtime discovery, syntax
answers, running blocks, persistent state, shared data, errors with original
line numbers, output, and shutdown.
"""

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import pid_alive, registry

from omnic.adapters.base import BlockRequest, WorkerContext
from omnic.adapters.javascript_adapter import JavaScriptAdapter
from omnic.adapters.python_adapter import PythonAdapter


class AdapterCase(unittest.TestCase):
    """Starts one worker per test and always closes it."""

    language = ""

    def setUp(self):
        if not self.language:
            self.skipTest("base class")
        self.adapter = registry().get(self.language)
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.file = str(Path(self.folder.name) / "program.poly")
        self.context = WorkerContext(file=self.file, scratch_dir=Path(self.folder.name))
        self.worker = self.adapter.start_worker(self.context)
        self.addCleanup(self.worker.close)
        self.output = []

    def run_block(self, code, store=None, line=1, timeout=20.0):
        return self.worker.run_block(
            BlockRequest(code=code, file=self.file, line=line, store=store or {}),
            timeout, lambda stream, text: self.output.append((stream, text)),
        )

    def text(self, stream="stdout"):
        return "".join(text for name, text in self.output if name == stream)


class PythonWorker(AdapterCase):
    language = "python"

    def test_runtime_is_found(self):
        status = self.adapter.find_runtime()
        self.assertTrue(status.available)
        self.assertRegex(status.version, r"^3\.\d+\.\d+$")

    def test_state_persists_between_blocks(self):
        self.assertTrue(self.run_block("counter = 1\ndef bump():\n    return counter + 1").ok)
        result = self.run_block("shared['value'] = bump()")
        self.assertEqual(result.store, {"value": 2})

    def test_shared_round_trip_with_nested_edits_and_deletes(self):
        store = {"items": [1, {"a": 1, "b": 2}], "gone": True}
        result = self.run_block(
            "shared['items'][1]['a'] = 10\ndel shared['items'][1]['b']\n"
            "del shared['gone']\nshared['new'] = None",
            store,
        )
        self.assertEqual(result.store, {"items": [1, {"a": 10}], "new": None})

    def test_output_streams(self):
        self.run_block("import sys\nprint('out')\nprint('err', file=sys.stderr)\n"
                       "sys.stdout.write('no newline')")
        self.assertEqual(self.text("stdout"), "out\nno newline")
        self.assertEqual(self.text("stderr"), "err\n")

    def test_non_ascii_output(self):
        self.run_block("print('héllo ☃ 日本')")
        self.assertEqual(self.text(), "héllo ☃ 日本\n")

    def test_runtime_error_reports_original_line(self):
        result = self.run_block("x = 1\ny = x / 0\n", line=40)
        self.assertEqual((result.error.kind, result.error.line), ("runtime", 41))
        self.assertIn("ZeroDivisionError", result.error.message)

    def test_error_inside_function_from_an_earlier_block(self):
        self.run_block("def fail():\n    raise ValueError('boom')", line=10)
        result = self.run_block("fail()", line=30)
        self.assertEqual(result.error.line, 11)
        self.assertEqual([(f.line, f.function) for f in result.error.trace],
                         [(30, ""), (11, "fail")])

    def test_output_before_an_error_is_kept(self):
        result = self.run_block("print('before')\nraise RuntimeError('stop')")
        self.assertFalse(result.ok)
        self.assertEqual(self.text(), "before\n")

    def test_unsupported_shared_value_names_the_entry(self):
        result = self.run_block("shared['bad'] = {1, 2}", line=5)
        self.assertEqual((result.error.kind, result.error.line), ("shared", 5))
        self.assertIn('shared["bad"] is a set', result.error.message)

    def test_local_values_may_be_anything(self):
        self.assertTrue(self.run_block("local = {1, 2}\nshared['n'] = len(local)").ok)

    def test_replacing_shared_with_a_dictionary_is_allowed(self):
        self.assertEqual(self.run_block("shared = {'fresh': 1}").store, {"fresh": 1})

    def test_shared_must_stay_a_dictionary(self):
        result = self.run_block("shared = 5")
        self.assertEqual(result.error.kind, "shared")

    def test_tuple_arrives_as_list(self):
        self.assertEqual(self.run_block("shared['p'] = (1, 2)").store, {"p": [1, 2]})

    def test_exit_request_stops_the_program(self):
        result = self.run_block("import sys\nsys.exit(3)")
        self.assertEqual(result.error.kind, "exit")
        self.assertIn("exit", result.error.message)

    def test_input_is_refused_with_an_explanation(self):
        result = self.run_block("input('name? ')")
        self.assertIn("Interactive input is not available", result.error.message)

    def test_timeout_stops_the_worker(self):
        self.run_block("import os\nshared['pid'] = os.getpid()")
        pid_result = self.run_block("import os\nshared['pid'] = os.getpid()")
        pid = pid_result.store["pid"]
        result = self.run_block("while True:\n    pass", timeout=1.0)
        self.assertEqual(result.error.kind, "timeout")
        self.worker.close()
        self.assertFalse(pid_alive(pid))

    def test_close_ends_the_process_and_is_repeatable(self):
        pid = self.run_block("import os\nshared['pid'] = os.getpid()").store["pid"]
        self.assertTrue(pid_alive(pid))
        self.worker.close()
        self.worker.close()
        self.assertFalse(pid_alive(pid))

    def test_cancel_interrupts_a_running_block(self):
        threading.Timer(0.5, self.context.cancel.set).start()
        result = self.run_block("while True:\n    pass", timeout=30.0)
        self.assertEqual(result.error.kind, "interrupted")

    def test_program_folder_is_importable(self):
        Path(self.folder.name, "helper_module.py").write_text("VALUE = 41\n", encoding="utf-8")
        result = self.run_block("import helper_module\nshared['v'] = helper_module.VALUE + 1")
        self.assertEqual(result.store, {"v": 42})

    def test_heavy_native_stderr_does_not_block(self):
        result = self.run_block(
            "import os\nos.write(2, b'x' * 300000)\nshared['done'] = True", timeout=20.0
        )
        self.assertEqual(result.store, {"done": True})

    def test_direct_stdout_write_is_passed_through_not_treated_as_a_reply(self):
        result = self.run_block("import os\nos.write(1, b'raw line\\n')\nshared['ok'] = 1")
        self.assertEqual(result.store, {"ok": 1})
        self.assertIn("raw line", self.text())


class JavaScriptWorker(AdapterCase):
    language = "javascript"

    def test_runtime_is_found(self):
        status = self.adapter.find_runtime()
        self.assertTrue(status.available)
        self.assertRegex(status.version, r"^\d+\.\d+\.\d+$")

    def test_state_persists_between_blocks(self):
        self.assertTrue(self.run_block("let counter = 1;\nfunction bump() { return counter + 1; }").ok)
        result = self.run_block("shared.value = bump();")
        self.assertEqual(result.store, {"value": 2})

    def test_shared_round_trip_with_nested_edits_and_deletes(self):
        store = {"items": [1, {"a": 1, "b": 2}], "gone": True}
        result = self.run_block(
            "shared.items[1].a = 10; delete shared.items[1].b;\n"
            "delete shared.gone; shared['new'] = null;",
            store,
        )
        self.assertEqual(result.store, {"items": [1, {"a": 10}], "new": None})

    def test_output_streams(self):
        self.run_block("console.log('out', 1, [2]);\nconsole.error('err');\n"
                       "process.stdout.write('no newline');")
        self.assertEqual(self.text("stdout"), "out 1 [ 2 ]\nno newline")
        self.assertEqual(self.text("stderr"), "err\n")

    def test_non_ascii_output(self):
        self.run_block("console.log('héllo ☃ 日本')")
        self.assertEqual(self.text(), "héllo ☃ 日本\n")

    def test_runtime_error_reports_original_line(self):
        result = self.run_block("const x = 1;\nmissing(x);\n", line=40)
        self.assertEqual((result.error.kind, result.error.line), ("runtime", 41))
        self.assertIn("ReferenceError: missing is not defined", result.error.message)

    def test_redeclaration_is_reported_at_the_block_start(self):
        # Node reports "already been declared" for the block as a whole, so
        # the best available line is the first line of that block.
        self.run_block("let once = 1;", line=3)
        result = self.run_block("\nlet once = 2;", line=20)
        self.assertEqual(result.error.line, 20)
        self.assertIn("already been declared", result.error.message)

    def test_error_inside_function_from_an_earlier_block(self):
        self.run_block("function fail() {\n  throw new Error('boom');\n}", line=10)
        result = self.run_block("fail();", line=30)
        self.assertEqual(result.error.line, 11)
        self.assertEqual([(f.line, f.function) for f in result.error.trace],
                         [(30, ""), (11, "fail")])

    def test_thrown_non_error_value(self):
        result = self.run_block("throw {code: 7};", line=9)
        self.assertEqual(result.error.line, 9)
        self.assertIn("code: 7", result.error.message)

    def test_unsupported_shared_values_name_the_entry(self):
        cases = {
            "shared.bad = undefined;": "undefined",
            "shared.bad = () => 1;": "function",
            "shared.bad = NaN;": "finite",
            "shared.bad = new Map();": "Map object",
            "shared.bad = 2 ** 60;": "too large",
            "shared.bad = [1, , 3];": "empty slot",
            "shared.bad = {}; shared.bad.self = shared.bad;": "circular",
            "shared.bad = { get x() { return 1; } };": "getter",
            "shared.bad = 10n;": "bigint",
        }
        for code, expected in cases.items():
            with self.subTest(code=code):
                result = self.run_block(code, line=5)
                self.assertEqual((result.error.kind, result.error.line), ("shared", 5))
                self.assertIn('shared["bad"]', result.error.message)
                self.assertIn(expected, result.error.message)

    def test_local_values_may_be_anything(self):
        self.assertTrue(self.run_block("const local = new Map(); shared.n = local.size;").ok)

    def test_shared_cannot_be_redeclared(self):
        result = self.run_block("let shared = {};")
        self.assertIn("already been declared", result.error.message)

    def test_assigning_a_new_object_to_shared_is_allowed(self):
        self.assertEqual(self.run_block("shared = {fresh: 1};").store, {"fresh": 1})

    def test_integral_float_comes_back_whole(self):
        result = self.run_block("shared.n = shared.n * 1;", {"n": 5.0})
        self.assertEqual(result.store, {"n": 5})
        self.assertIsInstance(result.store["n"], int)

    def test_dunder_proto_key_is_plain_data(self):
        result = self.run_block("shared.copy = Object.keys(shared.data);", {"data": {"__proto__": 1}})
        self.assertEqual(result.store["data"], {"__proto__": 1})
        self.assertEqual(result.store["copy"], ["__proto__"])

    def test_exit_request_stops_the_program(self):
        result = self.run_block("process.exit(3);")
        self.assertEqual(result.error.kind, "exit")

    def test_require_resolves_node_modules(self):
        result = self.run_block("const path = require('path'); shared.base = path.basename('a/b.txt');")
        self.assertEqual(result.store, {"base": "b.txt"})

    def test_timeout_stops_the_worker(self):
        pid = self.run_block("shared.pid = process.pid;").store["pid"]
        result = self.run_block("while (true) {}", timeout=1.0)
        self.assertEqual(result.error.kind, "timeout")
        self.worker.close()
        self.assertFalse(pid_alive(pid))

    def test_close_ends_the_process_and_is_repeatable(self):
        pid = self.run_block("shared.pid = process.pid;").store["pid"]
        self.assertTrue(pid_alive(pid))
        self.worker.close()
        self.worker.close()
        self.assertFalse(pid_alive(pid))

    def test_background_error_is_reported_at_close(self):
        self.run_block("setTimeout(() => { throw new Error('late failure'); }, 0);")
        time.sleep(0.5)
        late = self.worker.close()
        self.assertIsNotNone(late)
        self.assertIn("late failure", late.message)

    def test_background_error_fails_the_next_block(self):
        self.run_block("setTimeout(() => { throw new Error('late failure'); }, 0);")
        time.sleep(0.5)
        result = self.run_block("shared.after = true;")
        self.assertFalse(result.ok)
        self.assertIn("late failure", result.error.message)

    def test_heavy_native_stderr_does_not_block(self):
        result = self.run_block(
            "require('fs').writeSync(2, 'x'.repeat(300000)); shared.done = true;", timeout=20.0
        )
        self.assertEqual(result.store, {"done": True})


class SyntaxAnswers(unittest.TestCase):
    def check(self, language, code):
        return registry().get(language).analyze(code).syntax

    def test_python_complete_incomplete_and_wrong(self):
        self.assertTrue(self.check("python", "x = [1,\n 2]").ok)
        for code in ("if x:", "data = [1,", "def f():", "try:\n    a()", '"""open'):
            with self.subTest(code=code):
                result = self.check("python", code)
                self.assertFalse(result.ok)
                self.assertTrue(result.incomplete)
        wrong = self.check("python", "x = 1\ny = = 2")
        self.assertFalse(wrong.ok)
        self.assertFalse(wrong.incomplete)
        self.assertEqual(wrong.line, 2)

    def test_javascript_complete_incomplete_and_wrong(self):
        self.assertTrue(self.check("javascript", "const x = [1,\n 2];").ok)
        for code in ("if (x) {", "data = [1,", "function f() {", "x = `open", "/* open", "call(1"):
            with self.subTest(code=code):
                result = self.check("javascript", code)
                self.assertFalse(result.ok)
                self.assertTrue(result.incomplete)
        wrong = self.check("javascript", "x = 1\ny = = 2")
        self.assertFalse(wrong.ok)
        self.assertFalse(wrong.incomplete)
        self.assertEqual(wrong.line, 2)

    def test_analysis_never_runs_code(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "created.txt"
            literal = repr(str(target))
            registry().get("python").analyze(f"open({literal}, 'w').write('x')")
            registry().get("javascript").analyze(
                f"require('fs').writeFileSync({literal}, 'x')"
            )
            self.assertFalse(target.exists())

    def test_builtin_names_come_from_the_runtimes(self):
        python = registry().get("python").builtin_names()
        javascript = registry().get("javascript").builtin_names()
        self.assertIn("print", python)
        self.assertNotIn("console", python)
        self.assertIn("console", javascript)
        self.assertIn("require", javascript)
        self.assertNotIn("print", javascript)


class MissingRuntimes(unittest.TestCase):
    def test_node_not_found(self):
        with mock.patch.dict(os.environ, {"OMNIC_NODE": ""}), \
                mock.patch("omnic.adapters.javascript_adapter.shutil.which", return_value=None):
            status = JavaScriptAdapter().find_runtime()
        self.assertFalse(status.available)
        self.assertIn("not found", status.problem)
        self.assertIn("nodejs.org", status.hint)

    def test_node_override_that_is_not_node(self):
        with mock.patch.dict(os.environ, {"OMNIC_NODE": "definitely-not-node-xyz"}):
            status = JavaScriptAdapter().find_runtime()
        self.assertFalse(status.available)
        self.assertIn("could not be run", status.problem)

    def test_node_too_old(self):
        fake = mock.Mock(stdout="v16.20.0\n")
        with mock.patch("omnic.adapters.javascript_adapter.subprocess.run", return_value=fake):
            status = JavaScriptAdapter().find_runtime()
        self.assertFalse(status.available)
        self.assertIn("too old", status.problem)

    def test_python_override_that_is_not_python(self):
        with mock.patch.dict(os.environ, {"OMNIC_PYTHON": "definitely-not-python-xyz"}):
            status = PythonAdapter().find_runtime()
        self.assertFalse(status.available)
        self.assertIn("OMNIC_PYTHON", status.problem)

    def test_python_override_too_old(self):
        fake = mock.Mock(stdout="3.8.10\n")
        with mock.patch.dict(os.environ, {"OMNIC_PYTHON": "python38"}), \
                mock.patch("omnic.adapters.python_adapter.subprocess.run", return_value=fake):
            status = PythonAdapter().find_runtime()
        self.assertFalse(status.available)
        self.assertIn("3.10 or newer", status.problem)


if __name__ == "__main__":
    unittest.main()
