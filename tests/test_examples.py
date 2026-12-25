"""Every file in examples/ behaves as the documentation says."""

import json
import os
import subprocess
import sys
import unittest
import urllib.request

from tests.helpers import ROOT, SRC, run_cli

EXAMPLES = ROOT / "examples"

# file name -> (exit code, exact standard output)
EXPECTED = {
    "hello.poly": (0, (
        "[python] Python produced 10\n"
        "[javascript] JavaScript changed it to 30\n"
        "[python] Python reads 30 [1, 2, 30]\n"
    )),
    "headerless.poly": (0, (
        "[python] Python computed the area: 28.27\n"
        "[javascript] JavaScript made a label: AREA IS 28.27\n"
        "[python] Python reads the label: AREA IS 28.27\n"
    )),
    "tags.poly": (0, (
        "[python] Python floor division gives 3\n"
        "[javascript] JavaScript joins text and number: 72\n"
    )),
    "report.poly": (0, (
        "[python] Readings: 5\n"
        "[python] Average:  21.1 °C\n"
        "[python] Highest:  24.0 °C\n"
    )),
    "c-stats.poly": (0, (
        "[python] Python prepared 5 samples\n"
        "[javascript] mean 13.00, standard deviation 2.53\n"
    )),
    "sales-report.poly": (0, (
        "[javascript] 4 orders (1 skipped), total $455.75, median $100.25\n"
        "[javascript]   south  $290.00\n"
        "[javascript]   north  $120.50\n"
        "[javascript]   east   $45.25\n"
    )),
    "needs-a-tag.poly": (3, ""),
    "error-line.poly": (1, "[python] Checking 3 prices\n"),
}


# Examples that run until stopped; each has its own test below.
KEEP_RUNNING = {"web-server.poly", "website.poly", "dynamic-site.poly", "todo-app.poly", "python-server.poly"}


class Examples(unittest.TestCase):
    def test_every_example_is_listed(self):
        on_disk = {path.name for path in EXAMPLES.glob("*.poly")}
        self.assertEqual(on_disk, set(EXPECTED) | KEEP_RUNNING)

    def test_website_example_serves_its_page_and_style(self):
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(EXAMPLES / "website.poly"), "--control-stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(SRC), PORT="0"),
        )
        try:
            address = process.stdout.readline().strip().split()[-1]
            self.assertTrue(address.startswith("http://127.0.0.1:"), address)
            with urllib.request.urlopen(address, timeout=10) as response:
                page = response.read().decode("utf-8")
            with urllib.request.urlopen(address + "style.css", timeout=10) as response:
                style = response.read().decode("utf-8")
            self.assertIn("<h1>Corner bookshop</h1>", page)
            self.assertIn("<tr><td>Emma</td><td>7.25</td></tr>", page)
            self.assertIn('<p id="total">Total: 28.75</p>', page)
            self.assertIn("#total { font-weight: bold; }", style)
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

    def test_dynamic_site_example_answers_each_search_with_python(self):
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(EXAMPLES / "dynamic-site.poly"), "--control-stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(SRC), PORT="0"),
        )
        try:
            address = process.stdout.readline().strip().split()[-1]
            self.assertTrue(address.startswith("http://127.0.0.1:"), address + process.stderr.read(200) if not address else address)

            def get(path):
                with urllib.request.urlopen(address + path, timeout=10) as response:
                    return response.read().decode("utf-8")

            self.assertIn("<p>5 books. Python searches them each time you type.</p>", get(""))
            self.assertIn("input { font-size", get("style.css"))
            austen = json.loads(get("search?q=austen"))
            self.assertEqual([book["title"] for book in austen], ["Emma", "Persuasion"])
            self.assertEqual([book["title"] for book in json.loads(get("search?q=du"))],
                             ["Dubliners", "Dune"])
            self.assertEqual(json.loads(get("search?q=nothing+here")), [])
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

    def test_web_server_example_serves_a_page(self):
        # PORT=0 lets the system pick a free port; the example prints it.
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(EXAMPLES / "web-server.poly"), "--control-stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", cwd=str(ROOT), env=dict(os.environ, PYTHONPATH=str(SRC), PORT="0"),
        )
        try:
            self.assertEqual(process.stdout.readline(), "[python] Python prepared the data\n")
            address = process.stdout.readline().strip().split()[-1]
            self.assertTrue(address.startswith("http://127.0.0.1:"), address)
            with urllib.request.urlopen(address, timeout=10) as response:
                page = response.read().decode("utf-8")
            self.assertIn("<h1>Omnic demo site</h1>", page)
            self.assertIn("<li>25</li>", page)
            self.assertEqual(process.stdout.readline(), "[javascript] request: /\n")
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

    def test_examples_run_as_documented(self):
        for name, (code, stdout) in EXPECTED.items():
            with self.subTest(example=name):
                result = run_cli("run", str(EXAMPLES / name), "--offline", cwd=str(ROOT),
                                 env={"PYTHONIOENCODING": "utf-8"})
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(result.stdout, stdout)

    def test_error_example_points_at_the_original_line(self):
        result = run_cli("run", str(EXAMPLES / "error-line.poly"), cwd=str(ROOT))
        self.assertIn("error-line.poly:5: error in JavaScript block", result.stderr)
        self.assertIn('"free" is not a price', result.stderr)
        self.assertIn("line 15", result.stderr)
        self.assertNotIn("never runs", result.stdout)

    def test_ambiguous_example_explains_itself(self):
        result = run_cli("run", str(EXAMPLES / "needs-a-tag.poly"), cwd=str(ROOT))
        self.assertIn("needs-a-tag.poly:2: error: Line 2 could be Python or JavaScript", result.stderr)
        self.assertIn("could not predict", result.stderr)

    def test_all_examples_can_be_inspected_offline(self):
        for name in sorted(set(EXPECTED) | KEEP_RUNNING):
            with self.subTest(example=name):
                result = run_cli("inspect", str(EXAMPLES / name), "--json", "--offline", cwd=str(ROOT))
                self.assertIn(result.returncode, (0, 3))


if __name__ == "__main__":
    unittest.main()
