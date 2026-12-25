"""The to-do website example, used the way a visitor uses it.

Each test is something a developer would expect from the program as written,
with no Omnic-specific changes. A test that shows a product bug stays here,
marked as an expected failure, until the bug is fixed.
"""

import json
import os
import subprocess
import sys
import unittest
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from tests.helpers import ROOT, SRC

APP = ROOT / "examples" / "todo-app.poly"
PY_SERVER = ROOT / "examples" / "python-server.poly"


class TodoApp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(APP), "--control-stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(SRC), PORT="0"),
        )
        line = cls.process.stdout.readline().strip()
        if "Open http://127.0.0.1:" not in line:
            cls.process.kill()
            raise AssertionError("no address printed: " + line + cls.process.stderr.read())
        cls.address = line.split()[-1]

    @classmethod
    def tearDownClass(cls):
        process = cls.process
        try:
            if process.poll() is None:
                process.stdin.write("stop\n")
                process.stdin.flush()
                process.wait(timeout=20)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            for stream in (process.stdin, process.stdout, process.stderr):
                try:
                    stream.close()
                except OSError:
                    pass

    def request(self, path, body=None):
        data = None if body is None else body.encode("utf-8")
        method = "GET" if body is None else "POST"
        call = urllib.request.Request(self.address + path, data=data, method=method)
        try:
            with urllib.request.urlopen(call, timeout=20) as response:
                return response.status, response.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read().decode("utf-8")

    def json(self, path, body=None):
        status, text = self.request(path, body)
        return status, json.loads(text)

    def test_1_page_and_style(self):
        status, page = self.request("")
        self.assertEqual(status, 200)
        self.assertIn("<h1>To-do</h1>", page)
        status, style = self.request("style.css")
        self.assertIn("li.done", style)

    def test_2_add_list_and_toggle(self):
        status, answer = self.json("add", "Write tests")
        self.assertEqual(status, 200, answer)
        new_id = answer["id"]
        status, tasks = self.json("tasks")
        self.assertIn({"id": new_id, "text": "Write tests", "done": False}, tasks)
        status, _ = self.json("toggle?id=%d" % new_id, "")
        self.assertEqual(status, 200)
        status, tasks = self.json("tasks")
        self.assertIn({"id": new_id, "text": "Write tests", "done": True}, tasks)

    def test_3_empty_task_gives_the_python_error(self):
        status, answer = self.json("add", "   ")
        self.assertEqual(status, 400)
        self.assertIn("a task needs some text", answer["error"])

    def test_4_many_visitors_at_once_lose_nothing(self):
        before = self.json("summary")[1]["total"]
        with ThreadPoolExecutor(max_workers=10) as pool:
            answers = list(pool.map(lambda n: self.json("add", "task %d" % n), range(40)))
        self.assertEqual([status for status, _ in answers], [200] * 40, answers[:3])
        self.assertEqual(self.json("summary")[1]["total"], before + 40)



class PythonServer(unittest.TestCase):
    """The other direction: a Python web server that calls JavaScript per request."""

    def test_renders_with_javascript_and_keeps_its_count_under_load(self):
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(PY_SERVER), "--timeout", "0", "--control-stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(SRC), PORT="0"),
        )
        try:
            line = process.stdout.readline().strip()
            self.assertIn("Open http://127.0.0.1:", line, process.stderr.read(500) if not line else line)
            address = line.split()[-1]

            def get(_=None):
                with urllib.request.urlopen(address, timeout=20) as response:
                    return response.headers.get("ETag"), response.read().decode("utf-8")

            tag, page = get()
            self.assertIn("<li>apples: 3</li><li>pears: 7</li>", page)
            self.assertRegex(tag, "^[0-9a-f]{12}$")  # Node's crypto, called from Python
            add = urllib.request.Request(address, data=json.dumps({"name": "plums", "qty": 2}).encode(),
                                         method="POST")
            with urllib.request.urlopen(add, timeout=20) as response:
                self.assertEqual(response.status, 204)
            self.assertIn("<li>plums: 2</li>", get()[1])
            with ThreadPoolExecutor(max_workers=10) as pool:
                pages = [body for _, body in pool.map(get, range(40))]
            numbers = {int(body.split("page ")[1].split("<")[0]) for body in pages}
            self.assertEqual(numbers, set(range(3, 43)))  # JavaScript's counter lost nothing
            process.stdin.write("stop\n")
            process.stdin.flush()
            self.assertEqual(process.wait(timeout=20), 130)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            for stream in (process.stdin, process.stdout, process.stderr):
                try:
                    stream.close()
                except OSError:
                    pass


if __name__ == "__main__":
    unittest.main()
