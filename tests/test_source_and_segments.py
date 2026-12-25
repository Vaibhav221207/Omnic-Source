"""Reading .poly files: headers, inline tags, and statement boundaries."""

import unittest

from tests.helpers import plan_for, poly, registry

from omnic.source import parse_source


def summary(plan):
    """(start_line, end_line, language) for each statement."""
    return [(s.start_line, s.end_line, s.language) for s in plan.statements]


class Headers(unittest.TestCase):
    def test_aliases_and_case(self):
        source = parse_source(poly("""
            [py]
            x = 1
            [JS]
            y = 2
            [Node]
            z = 3
            [python]
            w = 4
        """), "t.poly", registry())
        self.assertEqual([h.language for h in source.headers],
                         ["python", "javascript", "javascript", "python"])

    def test_header_region_is_one_block_even_for_the_same_language(self):
        plan = plan_for("""
            [python]
            a = 1
            [python]
            b = 2
        """)
        self.assertEqual([(b.start_line, b.end_line) for b in plan.blocks], [(2, 2), (4, 4)])

    def test_unknown_header_is_reported_with_its_line(self):
        plan = plan_for("""
            [python]
            x = 1
            [ruby]
            puts 1
        """)
        self.assertFalse(plan.runnable)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("header", 3))
        self.assertIn("[ruby]", problem.message)
        self.assertIn("[python]", problem.message)

    def test_auto_header_returns_to_detection(self):
        plan = plan_for("""
            [python]
            x = 1
            [auto]
            console.log("js")
        """)
        self.assertEqual(summary(plan), [(2, 2, "python"), (4, 4, "javascript")])
        self.assertEqual(plan.statements[1].method, "names")

    def test_empty_header_region_makes_no_block(self):
        plan = plan_for("""
            [python]

            [javascript]
            console.log(1);
        """)
        self.assertEqual(len(plan.blocks), 1)

    def test_header_wins_over_tag_text(self):
        # Under a header nothing is treated as a tag: `// py` is Python code here.
        plan = plan_for("""
            [python]
            py = 2
            x = 9 // py
            print(x)
        """)
        self.assertTrue(plan.runnable)
        self.assertEqual(plan.statements[0].method, "header")
        self.assertIn("9 // py", plan.blocks[0].code)

    def test_windows_line_endings_and_bom(self):
        source = parse_source("﻿[python]\r\nx = 1\r\n", "t.poly", registry())
        self.assertEqual(source.headers[0].line, 1)
        self.assertEqual(source.regions[1].lines[0].raw, "x = 1")


class Tags(unittest.TestCase):
    def test_tag_selects_language_and_is_removed(self):
        plan = plan_for("""
            x = 5 # py
            y = 6 // js
        """)
        self.assertEqual(summary(plan), [(1, 1, "python"), (2, 2, "javascript")])
        self.assertEqual([s.method for s in plan.statements], ["tag", "tag"])
        self.assertEqual(plan.blocks[0].code, "x = 5")
        self.assertEqual(plan.blocks[1].code, "y = 6")

    def test_either_marker_works_with_either_language(self):
        plan = plan_for("""
            x = 5 // py
            y = 6 # js
        """)
        self.assertEqual(summary(plan), [(1, 1, "python"), (2, 2, "javascript")])

    def test_tag_text_inside_a_string_is_data(self):
        plan = plan_for("""
            print("not a tag // js")
            console.log('nor this # py')
        """)
        self.assertEqual(summary(plan), [(1, 1, "python"), (2, 2, "javascript")])
        self.assertIn("// js", plan.blocks[0].code)
        self.assertIn("# py", plan.blocks[1].code)

    def test_tag_on_last_line_covers_the_whole_statement(self):
        plan = plan_for("""
            data = [
                1,
                2,
            ] # py
        """)
        self.assertEqual(summary(plan), [(1, 4, "python")])
        self.assertEqual(plan.statements[0].method, "tag")

    def test_tagged_statement_must_be_valid_in_that_language(self):
        plan = plan_for("""
            console.log("valid in both") # py
            let q = 1 // py
        """)
        problems = [p for p in plan.errors if p.kind == "syntax"]
        self.assertEqual([p.line for p in problems], [2])
        self.assertIn("tagged as Python", problems[0].message)

    def test_tag_only_line_is_a_comment(self):
        plan = plan_for("""
            # py
            print("hello")
        """)
        self.assertEqual(summary(plan), [(2, 2, "python")])

    def test_tag_positions_are_reported(self):
        source = parse_source("x = 5  // js\n", "t.poly", registry())
        tag = source.regions[0].lines[0].tag
        self.assertEqual((tag.language, tag.marker, tag.column, tag.end_column),
                         ("javascript", "//", 8, 13))


class Boundaries(unittest.TestCase):
    def test_python_compound_statements(self):
        plan = plan_for("""
            import os
            def area(w, h):
                result = w * h

                return result

            if area(2, 3) > 5:
                print("big")
            elif area(2, 3) > 1:
                print("medium")
            else:
                print("small")
            try:
                os.stat("missing")
            except OSError:
                print("no file")
            finally:
                print("done")
        """)
        self.assertTrue(plan.runnable, plan.problems)
        self.assertEqual(summary(plan), [
            (1, 1, "python"), (2, 5, "python"), (7, 12, "python"), (13, 18, "python"),
        ])

    def test_javascript_compound_statements(self):
        plan = plan_for("""
            function area(w, h) {
              const result = w * h;

              return result;
            }
            if (area(2, 3) > 5) {
              console.log("big");
            }
            else {
              console.log("small");
            }
            const list = [1, 2, 3]
              .map((n) => n * 2)
              .filter((n) => n > 2);
            try {
              JSON.parse("{");
            } catch (error) {
              console.log("bad");
            }
        """)
        self.assertTrue(plan.runnable, plan.problems)
        self.assertEqual(summary(plan), [
            (1, 5, "javascript"), (6, 11, "javascript"), (12, 14, "javascript"),
            (15, 19, "javascript"),
        ])

    def test_leading_dot_continuation_joins_previous_statement(self):
        plan = plan_for("""
            const total = [1, 2, 3]
            .reduce((a, b) => a + b, 0);
            console.log(total);
        """)
        self.assertEqual(summary(plan)[0], (1, 2, "javascript"))

    def test_multiline_brackets_and_strings(self):
        plan = plan_for('''
            text = """first
            [python]-looking lines inside a string are still headers, so avoid them
            """ # py
        ''')
        # The middle line is not a header because it has other text on it.
        self.assertEqual(summary(plan), [(1, 3, "python")])

    def test_comments_between_statements_do_not_break_either_language(self):
        plan = plan_for("""
            # a Python-style comment
            print("one")
            // a JavaScript-style comment
            console.log("two");
            # another
            print("three")
        """)
        self.assertTrue(plan.runnable, plan.problems)
        self.assertEqual(summary(plan), [(2, 2, "python"), (4, 4, "javascript"), (6, 6, "python")])

    def test_block_comment_is_a_comment_not_a_statement(self):
        # Found by the evaluation set: a /* ... */ comment used to be reported
        # as its own JavaScript statement and split the surrounding block.
        plan = plan_for("""
            print("one")
            /* a block comment
               over two lines */
            print("two")
        """)
        self.assertEqual(summary(plan), [(1, 1, "python"), (4, 4, "python")])
        self.assertEqual(len(plan.blocks), 1)

    def test_consecutive_same_language_statements_form_one_block(self):
        plan = plan_for("""
            print("a")
            # comment
            print("b")

            console.log("c");
            print("d")
        """)
        self.assertEqual([(b.language, b.start_line, b.end_line) for b in plan.blocks], [
            ("python", 1, 3), ("javascript", 5, 5), ("python", 6, 6),
        ])
        # The comment line between the statements is blanked, so line numbers hold.
        self.assertEqual(plan.blocks[0].code, 'print("a")\n\nprint("b")')

    def test_syntax_error_reports_every_language_and_the_line(self):
        plan = plan_for("""
            print("fine")
            value = = 3
            print("also fine")
        """)
        self.assertFalse(plan.runnable)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("syntax", 2))
        self.assertEqual(len(problem.details), 2)
        self.assertTrue(problem.details[0].startswith("Python:"))
        self.assertTrue(problem.details[1].startswith("JavaScript:"))
        # The statements around the error are still recognised.
        self.assertEqual(summary(plan)[0], (1, 1, "python"))
        self.assertEqual(summary(plan)[2], (3, 3, "python"))

    def test_header_block_syntax_error_has_original_line(self):
        plan = plan_for("""
            [python]
            x = 1

            y = = 2
        """)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("syntax", 4))
        self.assertIn("Python syntax error", problem.message)

    def test_unclosed_bracket_reports_the_statement_start(self):
        plan = plan_for("""
            print("ok")
            items = [1, 2
            print("after")
        """)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("syntax", 2))

    def test_two_tags_in_one_statement_is_an_error(self):
        plan = plan_for("""
            data = [ # py
                1,
            ] // js
        """)
        self.assertEqual(plan.errors[0].kind, "tag")

    def test_empty_file(self):
        plan = plan_for("\n\n# only a comment\n")
        self.assertTrue(plan.runnable)
        self.assertEqual(plan.blocks, [])


if __name__ == "__main__":
    unittest.main()
