"""Plain variables cross between languages with no `shared[...]`.

A top-level name that both languages mention is one variable for the whole
file: when one language changes it, the other sees the new value the next time
it runs. Only values that can cross (see shared.py) are carried; anything else
fails at the line that needs it, with a message that says why.
"""

import unittest

from tests.helpers import run_text

from omnic.errors import EXIT_BLOCK_FAILED, EXIT_OK


class PlainVariables(unittest.TestCase):
    def test_python_value_is_used_by_javascript_without_headers_or_shared(self):
        run = run_text("""
            total = 0
            for n in [1, 2, 3]:
                total += n
            print("python total", total)

            const doubled = total * 2;
            console.log("js doubled", doubled);
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "python total 6\njs doubled 12\n")

    def test_the_same_program_works_with_headers(self):
        run = run_text("""
            [python]
            total = 6

            [javascript]
            const doubled = total * 2;
            console.log(doubled);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "12\n"), run.failures)

    def test_javascript_value_is_used_by_python(self):
        run = run_text("""
            [javascript]
            const label = "ready";
            const sizes = [1, 2, 3];

            [python]
            print(label, sum(sizes))
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "ready 6\n"), run.failures)

    def test_a_change_made_by_the_other_language_comes_back(self):
        run = run_text("""
            [python]
            count = 0

            [javascript]
            count += 1;

            [python]
            count += 1
            print(count)

            [javascript]
            count += 1;
            console.log(count);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "2\n3\n"), run.failures)

    def test_the_languages_can_take_turns_many_times(self):
        blocks = ["[python]\nx = 0\n"]
        for turn in range(10):
            blocks.append("[javascript]\nx += 1;\n" if turn % 2 == 0 else "[python]\nx += 1\n")
        blocks.append('[python]\nprint("FINAL", x)\n')
        run = run_text("\n".join(blocks))
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "FINAL 10\n"), run.failures)

    def test_changing_a_list_in_place_is_seen_by_the_other_language(self):
        run = run_text("""
            [python]
            items = [1, 2]

            [javascript]
            items.push(3);
            items[0] += 10;

            [python]
            items.append(4)
            print(items)

            [javascript]
            console.log(JSON.stringify(items));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "[11, 2, 3, 4]\n[11,2,3,4]\n"), run.failures)

    def test_a_dictionary_crosses_and_keeps_its_shape(self):
        run = run_text("""
            [python]
            config = {"rate": 3, "names": ["a", "b"]}

            [javascript]
            console.log(config.rate * 2, config.names.length);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "6 2\n"), run.failures)


class JavaScriptBindings(unittest.TestCase):
    def test_a_let_variable_is_updated_when_python_changes_it(self):
        run = run_text("""
            [javascript]
            let x = 1;

            [python]
            x = x + 41

            [javascript]
            console.log(x);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "42\n"), run.failures)

    def test_a_const_cannot_be_changed_from_python_and_says_so(self):
        run = run_text("""
            [javascript]
            const x = 1;

            [python]
            x = 2

            [javascript]
            console.log(x);
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        message = run.error.message
        self.assertIn("`x`", message)
        self.assertIn("const", message)
        self.assertEqual(run.error.line, 8)

    def test_a_function_sees_the_newer_value_when_it_is_called_later(self):
        run = run_text("""
            [python]
            rate = 2

            [javascript]
            function scale(x) { return x * rate; }
            console.log(scale(5));

            [python]
            rate = 10

            [javascript]
            console.log(scale(5));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "10\n50\n"), run.failures)

    def test_python_function_that_reads_a_javascript_name_sees_the_newer_value(self):
        run = run_text("""
            [javascript]
            let unit = 2;

            [python]
            def scale(x):
                return x * unit

            print(scale(5))

            [javascript]
            unit = 10;

            [python]
            print(scale(5))
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "10\n50\n"), run.failures)


class WhatDoesNotCross(unittest.TestCase):
    def test_a_python_function_read_by_javascript_fails_at_that_line_with_advice(self):
        run = run_text("""
            [python]
            def halve(n):
                return n / 2

            [javascript]
            console.log(halve(10));
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("`halve`", run.error.message)
        self.assertIn("function", run.error.message)
        self.assertIn("python.halve", run.error.message)
        self.assertEqual(run.error.line, 6)

    def test_a_value_that_cannot_be_shared_names_its_type(self):
        run = run_text("""
            [python]
            tags = {1, 2}

            [javascript]
            console.log(tags.length);
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("`tags`", run.error.message)
        self.assertIn("set", run.error.message)

    def test_names_only_one_language_uses_are_never_exported(self):
        # sqlite3 connections cannot be shared, and nothing needs this one.
        run = run_text("""
            [python]
            import sqlite3
            conn = sqlite3.connect(":memory:")
            print("opened")

            [javascript]
            console.log("javascript ran");
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "opened\njavascript ran\n"), run.failures)

    def test_a_python_variable_never_replaces_a_javascript_built_in(self):
        run = run_text("""
            [python]
            URL = "not a url"

            [javascript]
            console.log(new URL("http://a.example/x").hostname);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "a.example\n"), run.failures)


class ExplicitSharingIsUnchanged(unittest.TestCase):
    def test_shared_still_works_next_to_plain_variables(self):
        run = run_text("""
            [python]
            shared["number"] = 5
            offset = 100

            [javascript]
            shared.number += offset;

            [python]
            print(shared["number"])
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "105\n"), run.failures)

    def test_names_that_only_one_language_defines_stay_local(self):
        run = run_text("""
            [python]
            secret = 1
            print(secret)

            [javascript]
            let other = 2;
            console.log(other);

            [python]
            print(secret)
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "1\n2\n1\n"), run.failures)


if __name__ == "__main__":
    unittest.main()
