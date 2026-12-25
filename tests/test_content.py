"""HTML and CSS blocks: found without headers, filled from shared data."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path

from tests.helpers import SRC, plan_for, poly, registry, run_text

from omnic.adapters.content_adapters import check_css, render, RenderError
from omnic.errors import EXIT_BLOCK_FAILED, EXIT_OK
from omnic.report import plan_json


def summary(plan):
    return [(s.start_line, s.end_line, s.language, s.method) for s in plan.statements]


class HtmlBlocks(unittest.TestCase):
    def test_html_is_found_without_a_header(self):
        plan = plan_for("""
            print("before")
            <!doctype html>
            <html>
              <body>
                <h1>Hello</h1>
                <br>
                <img src="a.png">
              </body>
            </html>
            console.log("after");
        """)
        self.assertTrue(plan.runnable, plan.problems)
        self.assertEqual(summary(plan), [
            (1, 1, "python", "names"), (2, 2, "html", "syntax"), (3, 9, "html", "syntax"),
            (10, 10, "javascript", "names"),
        ])
        self.assertEqual([(b.language, b.start_line, b.end_line) for b in plan.blocks],
                         [("python", 1, 1), ("html", 2, 9), ("javascript", 10, 10)])

    def test_placeholders_are_filled_and_made_safe(self):
        run = run_text("""
            shared["title"] = "Fish & <chips>"
            shared["user"] = {"name": "Ada", "tags": ["a", "b"]}
            shared["count"] = 3
            shared["raw"] = "<b>bold</b>"
            <h1>{{ title }}</h1>
            <p>{{ user.name }} has {{count}} items, first tag {{ user.tags.0 }}</p>
            <div>{{{ raw }}}</div>
            <code>\\{{ kept }}</code>
            <script>const user = {{{ user }}};</script>
            print(shared["html"])
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, (
            "<h1>Fish &amp; &lt;chips&gt;</h1>\n"
            "<p>Ada has 3 items, first tag a</p>\n"
            "<div><b>bold</b></div>\n"
            "<code>{{ kept }}</code>\n"
            '<script>const user = {"name": "Ada", "tags": ["a", "b"]};</script>\n'
        ))

    def test_html_blocks_add_up_in_file_order(self):
        run = run_text("""
            <header>top</header>
            shared["middle"] = "from Python"  # py
            <main>{{ middle }}</main>
            console.log(shared.html.split("\\n").length, shared.html.includes("from Python"));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "2 true\n"), run.failures)

    def test_missing_placeholder_names_its_line(self):
        run = run_text("""
            <div>
              <p>{{ nobody.set.this }}</p>
            </div>
            print("never")
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertEqual(run.error.line, 2)
        self.assertIn('shared has no entry "nobody"', run.error.message)
        self.assertEqual(run.stdout, "")

    def test_shared_html_must_be_text(self):
        run = run_text('shared["html"] = 5  # py\n<p>x</p>\n')
        self.assertEqual(run.error.kind, "shared")
        self.assertIn('shared["html"] must be text', run.error.message)

    def test_unclosed_tag_is_reported_where_it_opened(self):
        plan = plan_for("""
            print("a")
            <section>
              <p>text</p>
            print("b")
        """)
        self.assertFalse(plan.runnable)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("syntax", 2))
        self.assertIn("<section> opened on line 1 is never closed", " ".join(problem.details))
        # Only the language it was plainly meant as is listed.
        self.assertEqual(len(problem.details), 1)

    def test_wrong_closing_tag(self):
        plan = plan_for("<div><span>x</div></span>\n")
        self.assertIn("</div> comes before </span>", " ".join(plan.errors[0].details))

    def test_optional_end_tags_and_script_content(self):
        plan = plan_for("""
            <ul>
              <li>one
              <li>two
            </ul>
            <script>
              if (1 < 2 && "</div>".length) { run({ a: 1 }); }
            </script>
        """)
        self.assertTrue(plan.runnable, plan.problems)
        self.assertEqual([s.language for s in plan.statements], ["html", "html"])

    def test_html_comment_alone_is_just_a_comment(self):
        plan = plan_for("<!-- nothing to see -->\nprint('x')\n")
        self.assertEqual(summary(plan), [(2, 2, "python", "names")])

    def test_header_also_works(self):
        run = run_text("[html]\n<p>{{ n }}</p>\n[python]\nprint(shared['html'])\n".replace(
            "[html]", "[python]\nshared['n'] = 1\n[html]"))
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "<p>1</p>\n"), run.failures)

    def test_errors_in_ordinary_code_do_not_mention_html_or_css(self):
        plan = plan_for("value = = 3\n")
        details = " ".join(plan.errors[0].details)
        self.assertIn("Python:", details)
        self.assertIn("JavaScript:", details)
        self.assertNotIn("HTML", details + plan.errors[0].message)
        self.assertNotIn("CSS", details + plan.errors[0].message)

    def test_content_languages_have_no_inline_tag(self):
        plan = plan_for("<p>x</p>\n")
        languages = {item["name"]: item for item in plan_json(plan, registry())["languages"]}
        self.assertEqual((languages["html"]["tag"], languages["css"]["tag"]), (None, None))
        self.assertTrue(languages["html"]["detectable"])
        self.assertTrue(languages["html"]["available"])
        candidates = plan_json(plan, registry())["statements"][0]["candidates"]
        self.assertEqual([c["language"] for c in candidates if c["syntax"] == "ok"], ["html"])


class CssBlocks(unittest.TestCase):
    def test_css_is_found_without_a_header(self):
        plan = plan_for("""
            print("a")
            body { margin: 0; font: 16px/1.4 sans-serif; }
            #main, .card:hover > a[href^="http"] {
              color: #264;
              --gap: 4px;
            }
            @import url("x.css");
            @media (max-width: 600px) {
              .card { display: none; }
            }
            @keyframes spin {
              from { transform: rotate(0deg); }
              50% { opacity: 0.5; }
              to { transform: rotate(360deg); }
            }
            console.log("b");
        """)
        self.assertTrue(plan.runnable, plan.problems)
        languages = [s.language for s in plan.statements]
        self.assertEqual(languages[0], "python")
        self.assertEqual(languages[-1], "javascript")
        self.assertEqual(set(languages[1:-1]), {"css"})
        self.assertEqual([(b.language, b.start_line, b.end_line) for b in plan.blocks],
                         [("python", 1, 1), ("css", 2, 15), ("javascript", 16, 16)])

    def test_an_id_rule_is_css_not_a_python_comment(self):
        run = run_text("""
            #banner {
              color: red;
            }
            # an ordinary comment {
            #TODO check this {
            print(shared["css"].count("banner"))
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "1\n"), run.failures)

    def test_css_adds_up_and_fills_placeholders(self):
        run = run_text("""
            shared["accent"] = "#c33"  # py
            a { color: {{ accent }}; }
            p { margin: 0; }
            console.log(shared.css);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "a { color: #c33; }\np { margin: 0; }\n"),
                         run.failures)

    def test_javascript_with_braces_is_not_taken_for_css(self):
        plan = plan_for("""
            class Box {}
            if (shared.ready) { shared.count = 1; }
            try { JSON.parse("{"); } catch (error) { console.log("bad"); }
            const settings = { color: "red" };
            function main() { return 1; }
        """)
        self.assertTrue(plan.runnable, plan.problems)
        self.assertEqual({s.language for s in plan.statements}, {"javascript"})

    def test_python_with_braces_is_not_taken_for_css(self):
        plan = plan_for("""
            config = {
                "a": 1,
            }
            table = {n: n * n for n in range(3)}
            print(config, table)
        """)
        self.assertEqual({s.language for s in plan.statements}, {"python"})

    def test_unclosed_rule(self):
        plan = plan_for("body {\n  margin: 0;\n")
        self.assertIn("rule opened on line 1 is never closed", " ".join(plan.errors[0].details))

    def test_check_css_directly(self):
        self.assertTrue(check_css("a { color: red }").ok)
        self.assertTrue(check_css("/* only a comment */").ok)
        self.assertTrue(check_css("h1,\nh2 {\n color: blue;\n}").ok)
        self.assertTrue(check_css("h1,").incomplete)
        self.assertFalse(check_css("else { x: y }").ok)
        self.assertFalse(check_css("a { color }").ok)
        self.assertFalse(check_css("color: red;").ok)
        self.assertFalse(check_css("}").ok)


class Rendering(unittest.TestCase):
    def test_values(self):
        store = {"n": 2, "f": 0.5, "yes": True, "none": None, "list": [1, "</script>"]}
        text = "{{ n }} {{ f }} {{ yes }} [{{ none }}] {{{ list }}}"
        self.assertEqual(render(text, store, escape=True, first_line=1),
                         '2 0.5 true [] [1, "<\\/script>"]')

    def test_uneven_braces(self):
        with self.assertRaises(RenderError):
            render("{{{ n }}", {"n": 1}, escape=True, first_line=1)

    def test_error_line(self):
        with self.assertRaises(RenderError) as caught:
            render("a\nb\n{{ missing }}", {}, escape=True, first_line=10)
        self.assertEqual(caught.exception.line, 12)


class WholeSite(unittest.TestCase):
    def test_one_file_website_is_served(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "site.poly"
        path.write_text(poly("""
            shared["title"] = "Tiny shop"
            shared["rows"] = "".join(f"<li>{n}</li>" for n in ["pen", "book"])

            <!doctype html>
            <html>
            <head><title>{{ title }}</title><link rel="stylesheet" href="/style.css"></head>
            <body><h1>{{ title }}</h1><ul>{{{ rows }}}</ul></body>
            </html>

            h1 { color: teal; }

            const http = require("http");
            const server = http.createServer((request, response) => {
              const css = request.url === "/style.css";
              response.setHeader("Content-Type", css ? "text/css" : "text/html; charset=utf-8");
              response.end(css ? shared.css : shared.html);
            });
            server.listen(0, "127.0.0.1", () => console.log("port", server.address().port));
        """), encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, "-m", "omnic", "run", str(path), "--control-stdin"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            encoding="utf-8", env=dict(os.environ, PYTHONPATH=str(SRC)),
        )
        try:
            line = process.stdout.readline()
            self.assertTrue(line.startswith("[javascript] port"), line + process.stderr.read() if not line else line)
            port = int(line.split()[-1])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as response:
                page = response.read().decode("utf-8")
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/style.css", timeout=10) as response:
                css = response.read().decode("utf-8")
            self.assertIn("<h1>Tiny shop</h1><ul><li>pen</li><li>book</li></ul>", page)
            self.assertEqual(css, "h1 { color: teal; }")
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
