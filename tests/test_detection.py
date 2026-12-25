"""Language detection layers, strict mode, and permissive mode.

These are the examples the rules were written against. They are NOT evidence
of accuracy on new programs; see evaluation/ for the separate evaluation set.
"""

import unittest

from tests.helpers import plan_for


def choices(plan):
    return [(s.language, s.method) for s in plan.statements]


class ExplicitAndSyntax(unittest.TestCase):
    def test_header_beats_everything(self):
        plan = plan_for("""
            [javascript]
            print = (value) => console.log(value);
            print("looks like Python, runs as JavaScript");
        """)
        self.assertEqual(choices(plan), [("javascript", "header")])

    def test_tag_beats_evidence(self):
        plan = plan_for('print("x") // js\n')
        self.assertEqual(choices(plan), [("javascript", "tag")])
        self.assertTrue(plan.runnable)

    def test_single_language_syntax(self):
        plan = plan_for("""
            const a = 1;
            b = 2 if a else 3
        """)
        self.assertEqual(choices(plan), [("javascript", "syntax"), ("python", "syntax")])
        self.assertIn("only valid as JavaScript", plan.statements[0].reasons[0])


class NameEvidence(unittest.TestCase):
    def test_builtin_names(self):
        plan = plan_for("""
            print(len("abc"))
            console.log(Math.max(1, 2))
            shared["flag"] = True
            shared["flag"] = false
        """)
        self.assertEqual(choices(plan), [
            ("python", "names"), ("javascript", "names"),
            ("python", "names"), ("javascript", "names"),
        ])

    # Plain variables cross between Python and JavaScript (names.py), so a
    # variable that only one language defines no longer rules the other out.
    # Built-ins (`print`, `console`) and names bound by def/class/function/import
    # still do, because those can never cross. The tests below were written for
    # the older rule (a variable defined in one runtime exists only there) and
    # now describe the new one.

    def test_variable_defined_in_one_runtime(self):
        # Once the case reported against the prototype: `local` exists only in
        # JavaScript. Python could now read it too, and the line does the same
        # thing in either language, so it joins the code that uses `local`.
        plan = plan_for("""
            const local = 7;
            shared["answer"] = local
            assert shared["answer"] == 7
        """)
        self.assertEqual(choices(plan)[1], ("javascript", "equivalent"))
        self.assertIn("`local` is used by the JavaScript code on line 1",
                      plan.statements[1].reasons[-1])
        self.assertTrue(plan.runnable)

    def test_later_use_decides_an_earlier_plain_assignment(self):
        plan = plan_for("""
            radius = 3
            import math
            print(math.pi * radius ** 2)
        """)
        self.assertEqual(choices(plan)[0], ("python", "equivalent"))
        self.assertIn("`radius` is used by the Python code on line 3", plan.statements[0].reasons[-1])

    def test_augmented_assignment_follows_the_only_language_that_uses_the_name(self):
        # Python could update a JavaScript variable now, so this is a
        # prediction (reported to the user), not a certainty.
        plan = plan_for("""
            let total = 0
            total += 5
        """)
        self.assertEqual(choices(plan)[1], ("javascript", "predicted"))

    def test_name_in_both_runtimes_is_carried_between_them(self):
        # One variable for the whole file, the last write wins: the reader
        # sees 2 whichever language runs the last line.
        plan = plan_for("""
            value = 1 # py
            value = 2 // js
            shared["v"] = value
        """)
        self.assertEqual(plan.statements[2].status, "resolved")
        self.assertTrue(plan.runnable)

    def test_a_name_from_the_other_language_is_not_a_conflict(self):
        # `print` is Python's; `local` can come from JavaScript.
        plan = plan_for("""
            const local = 7;
            print(local)
        """)
        statement = plan.statements[1]
        self.assertEqual((statement.language, statement.method), ("python", "names"))
        self.assertFalse(statement.conflict)
        self.assertTrue(plan.runnable)

    def test_user_defined_print_in_javascript_removes_the_builtin_clue(self):
        plan = plan_for("""
            function print(value) { console.log(value); }
            print("who runs this?")
        """)
        self.assertEqual(plan.statements[1].status, "unresolved")

    def test_dynamic_scope_switches_name_evidence_off(self):
        plan = plan_for("""
            from os.path import *
            shared["p"] = basename("a/b")
        """)
        # `basename` came from a star import, so Python cannot be ruled out,
        # and JavaScript has no `basename`: only Python survives.
        self.assertEqual(choices(plan)[1], ("python", "names"))
        plan = plan_for("""
            from os.path import *
            const helper = 1;
            shared["p"] = helper
        """, predict=False)
        # Python might define `helper` through the star import, so the firm
        # rule does not claim to know.
        self.assertEqual(plan.statements[2].status, "unresolved")
        # The predictor may: `helper` is visibly defined only in JavaScript.
        plan = plan_for("""
            from os.path import *
            const helper = 1;
            shared["p"] = helper
        """)
        self.assertEqual(choices(plan)[2], ("javascript", "predicted"))

    def test_two_plain_definers_follow_their_later_use(self):
        # Both assignments are plain values, so they are placed together, in
        # the language of the code that uses the name (0.3).
        plan = plan_for("""
            count = 1
            count = 2
            print(count)
        """)
        self.assertEqual(choices(plan), [
            ("python", "equivalent"), ("python", "equivalent"), ("python", "names"),
        ])
        self.assertIn("used by the Python code on line 3", plan.statements[0].reasons[-1])

    def test_two_definers_that_are_not_plain_follow_their_later_use_as_a_prediction(self):
        # Not in the portable form, so the same-effect rule cannot place them,
        # but only Python uses `count`: predicted, and reported as such.
        plan = plan_for("""
            count = 1 + 1
            count = 2 + 2
            print(count)
        """)
        self.assertEqual(choices(plan), [
            ("python", "predicted"), ("python", "predicted"), ("python", "names"),
        ])

    def test_a_function_body_shows_which_language_uses_a_name(self):
        plan = plan_for("""
            limit = 10
            def check(n):
                return n < limit
        """)
        self.assertEqual(choices(plan)[0], ("python", "equivalent"))
        plan = plan_for("""
            limit = 10
            function check(n) { return n < limit; }
        """)
        self.assertEqual(choices(plan)[0], ("javascript", "equivalent"))

    def test_a_name_used_inside_functions_of_both_languages_is_carried_between_them(self):
        # Before plain variables crossed, no placement satisfied both
        # functions and the line stayed open. Now either placement works.
        plan = plan_for("""
            limit = 10
            def check(n):
                return n < limit
            function check2(n) { return n < limit; }
        """, predict=False)
        self.assertEqual(plan.statements[0].status, "resolved")
        self.assertIn("carried between the languages", plan.statements[0].reasons[-1])
        self.assertTrue(plan.runnable)

    def test_object_keys_and_properties_are_not_names(self):
        plan = plan_for("""
            let user = {name: "Ada"}
            shared["n"] = user.name
        """)
        self.assertEqual(choices(plan)[1], ("javascript", "predicted"))


class PatternEvidence(unittest.TestCase):
    def test_methods_only_one_language_has(self):
        plan = plan_for("""
            shared["items"].push(4)
            shared["items"].append(4)
            shared["size"] = shared["items"].length
            shared["name"] = shared["name"].upper()
        """)
        self.assertEqual(choices(plan), [
            ("javascript", "pattern"), ("python", "pattern"),
            ("javascript", "pattern"), ("python", "pattern"),
        ])

    def test_shared_access_forms(self):
        plan = plan_for("""
            shared.total = 3
            shared.update({"total": 4})
        """)
        self.assertEqual(choices(plan), [("javascript", "pattern"), ("python", "pattern")])

    def test_patterns_pointing_both_ways_are_unresolved(self):
        plan = plan_for('shared["a"].push(shared["b"].upper())\n')
        self.assertEqual(plan.statements[0].status, "unresolved")
        self.assertIn("different languages", plan.statements[0].reasons[0])

    def test_semicolon_is_only_a_hint(self):
        plan = plan_for('shared["same"] = shared["a"] == 1;\n')
        statement = plan.statements[0]
        self.assertEqual(statement.status, "unresolved")
        self.assertTrue(any("semicolon" in hint for hint in statement.hints))


class SameEffect(unittest.TestCase):
    """Statements whose language cannot change the result are not asked about."""

    def test_plain_shared_values_join_the_code_before_them(self):
        plan = plan_for("""
            print("start")
            shared["limit"] = 10
            shared["names"] = ["Lin", "Mo"]
            shared["box"] = {"w": 2, "h": -0.5, "tags": []}
            console.log(shared.limit);
        """)
        self.assertTrue(plan.runnable, plan.problems)
        self.assertEqual(choices(plan), [
            ("python", "names"), ("python", "equivalent"), ("python", "equivalent"),
            ("python", "equivalent"), ("javascript", "names"),
        ])
        self.assertIn("makes no difference", plan.statements[1].reasons[0])
        self.assertIn("Python code on line 1", plan.statements[1].reasons[0])
        # They become part of the Python block instead of blocks of their own.
        self.assertEqual([(b.language, b.start_line, b.end_line) for b in plan.blocks],
                         [("python", 1, 4), ("javascript", 5, 5)])

    def test_at_the_start_it_joins_the_code_after_it(self):
        plan = plan_for("""
            shared["base"] = 4
            console.log(shared.base * 2);
        """)
        self.assertEqual(choices(plan)[0], ("javascript", "equivalent"))

    def test_copying_one_entry_to_another(self):
        plan = plan_for("""
            print("x")
            shared["copy"] = [shared["a"], {"b": shared["b"]}]
        """)
        self.assertEqual(choices(plan)[1], ("python", "equivalent"))

    def test_statements_whose_meaning_differs_are_still_asked(self):
        for line in [
            'shared["x"] = 7 // 2',          # floor division or a comment
            'shared["x"] = 2.0',             # float in Python, whole number in JavaScript
            'shared["x"] = 1e3',
            'shared["x"] = shared["a"] == 1',  # comparison rules differ
            'shared["x"] = shared["a"][-1]',  # last item or undefined
            'shared["x"] = {"__proto__": 1}',  # special key in JavaScript
            'shared["x"] = (1)',              # outside the checked form
            'shared["x"] = 9007199254740993',  # too large to be exact in JavaScript
            'total = 5 + 1',                  # operators are not covered
            'shared["a"].sort()',             # numbers sort differently
            'shared["a"].pop()',              # an empty list fails only in Python
        ]:
            with self.subTest(line=line):
                plan = plan_for('print("x")\n' + line + "\n", predict=False)
                self.assertEqual(plan.statements[1].status, "unresolved")

    def test_escapes_in_text_are_not_covered(self):
        plan = plan_for('print("x")\nshared["x"] = "tab\\there"\n', predict=False)
        self.assertEqual(plan.statements[1].status, "unresolved")

    def test_explicit_choices_and_conflicts_are_untouched(self):
        plan = plan_for("""
            print("x")
            shared["limit"] = 10 // js
        """)
        self.assertEqual(choices(plan)[1], ("javascript", "tag"))

    def test_with_no_decided_neighbour_it_uses_the_first_language(self):
        plan = plan_for('shared["only"] = 1\n')
        self.assertEqual(choices(plan), [("python", "equivalent")])
        self.assertIn("first language", plan.statements[0].reasons[0])

    def test_reverse_is_the_same_everywhere(self):
        plan = plan_for("""
            print("x")
            shared["a"].reverse()
            letters = ["a", "b"]
            letters.reverse()
            print(letters)
        """)
        # The shared entry and the `letters` lines are placed by the
        # same-effect rule (a variable no longer proves its language).
        self.assertEqual(choices(plan)[1:], [
            ("python", "equivalent"), ("python", "equivalent"), ("python", "equivalent"),
            ("python", "names"),
        ])
        plan = plan_for("""
            console.log("x");
            shared["a"].reverse()
        """)
        self.assertEqual(choices(plan)[1], ("javascript", "equivalent"))

    def test_an_unused_plain_variable_joins_its_neighbour(self):
        plan = plan_for("""
            console.log("start");
            note = "never read"
        """)
        self.assertEqual(choices(plan)[1], ("javascript", "equivalent"))
        self.assertIn("no other code uses `note`", plan.statements[1].reasons[-1])

    def test_a_name_used_by_an_undecided_line_stays_open(self):
        plan = plan_for("""
            first = "Lin"
            whole = first + " Mo"
            print(whole)
        """)
        # `whole = first + " Mo"` is predicted from its later use, because `+`
        # is outside the portable form; `first` is placed by the same-effect rule.
        self.assertEqual(choices(plan), [
            ("python", "equivalent"), ("python", "predicted"), ("python", "names"),
        ])
        plan = plan_for("""
            first = "Lin"
            whole = first + " Mo"
            shared["w"] = whole
        """, predict=False)
        # Without prediction the `+` line and the line that reads it stay open.
        self.assertEqual([s.status for s in plan.statements], ["resolved", "unresolved", "unresolved"])
        self.assertIn("no decided code creates", plan.statements[2].reasons[-1])

    def test_a_name_used_by_both_languages_is_carried_between_them(self):
        # Two definers, used by both languages. Before plain variables crossed,
        # no placement could satisfy both; now either one works.
        plan = plan_for("""
            size = 3
            size = 4
            def show():
                print(size)
            function show2() { console.log(size); }
        """, predict=False)
        self.assertEqual([s.status for s in plan.statements[:2]], ["resolved", "resolved"])
        self.assertIn("carried between the languages", plan.statements[0].reasons[-1])
        self.assertTrue(plan.runnable)

    def test_files_that_create_names_invisibly_keep_asking(self):
        plan = plan_for("""
            from os.path import *
            size = 3
            console.log("x");
        """, predict=False)
        self.assertEqual(plan.statements[1].status, "unresolved")

    def test_built_in_names_are_not_treated_as_plain_variables(self):
        for line in ["print = 5", "name = len", "console = 1", "undefined = 2"]:
            with self.subTest(line=line):
                plan = plan_for('shared["x"] = 1\n' + line + "\n")
                self.assertNotEqual(plan.statements[-1].method, "equivalent")

    def test_a_variable_nobody_creates_is_not_copied(self):
        plan = plan_for('print("x")\nshared["copy"] = nowhere\n', predict=False)
        self.assertEqual(plan.statements[1].status, "unresolved")

    def test_program_runs_with_the_same_result(self):
        from tests.helpers import run_text

        run = run_text("""
            shared["sizes"] = [3, 4]
            print(sum(shared["sizes"]))
            shared["label"] = "total"
            console.log(shared.label, shared.sizes.length);
        """)
        self.assertEqual(run.exit_code, 0, run.failures)
        self.assertEqual(run.stdout, "7\ntotal 2\n")


class StrictAndPermissive(unittest.TestCase):
    AMBIGUOUS = """
        shared["count"] = 7 // 2
        print(shared["count"])
    """

    def test_strict_asks_and_explains_when_nothing_decides(self):
        plan = plan_for(self.AMBIGUOUS, predict=False)
        self.assertFalse(plan.runnable)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("unresolved", 1))
        self.assertIn("could be Python or JavaScript", problem.message)
        self.assertIn("`# py`", problem.message)
        self.assertIn("`// js`", problem.message)
        details = " ".join(problem.details)
        self.assertIn("floor division", details)
        self.assertIn("starts a comment", details)

    def test_equality_note(self):
        plan = plan_for('shared["same"] = shared["a"] == shared["b"]\n', predict=False)
        self.assertIn("convert types", " ".join(plan.errors[0].details))

    def test_tag_resolves_it(self):
        plan = plan_for("""
            shared["count"] = 7 // 2 # py
            print(shared["count"])
        """)
        self.assertTrue(plan.runnable)

    def test_permissive_guesses_with_a_warning(self):
        plan = plan_for(self.AMBIGUOUS, permissive=True, predict=False)
        self.assertTrue(plan.runnable)
        statement = plan.statements[0]
        self.assertEqual((statement.status, statement.method), ("guessed", "guess"))
        self.assertEqual(statement.language, "python")  # nearest decided statement
        warning = plan.warnings[0]
        self.assertEqual((warning.kind, warning.line), ("guess", 1))
        self.assertIn("permissive", warning.message)

    def test_permissive_does_not_hide_syntax_errors(self):
        plan = plan_for("value = = 3\n", permissive=True)
        self.assertFalse(plan.runnable)

    def test_no_numeric_confidence_for_local_evidence(self):
        plan = plan_for('print("x")\n')
        self.assertIsNone(plan.statements[0].classifier_confidence)


if __name__ == "__main__":
    unittest.main()


class CertainFailures(unittest.TestCase):
    def test_text_plus_number_rules_out_python(self):
        plan = plan_for('console.log("x");\nshared["label"] = "Total: " + 5\n')
        self.assertEqual(choices(plan)[1], ("javascript", "failure"))
        self.assertIn("always raises TypeError in Python", plan.statements[1].reasons[0])

    def test_only_code_that_always_runs_counts(self):
        for line in [
            'shared["x"] = shared["ok"] and "a" + 1',   # may never run
            'shared["x"] = ("a" + 1) if shared["ok"] else 0',
            'f = lambda: "a" + 1',
            'shared["x"] = ["a" + 1 for _ in shared["empty"]]',
        ]:
            with self.subTest(line=line):
                plan = plan_for(line + "\n", predict=False)
                self.assertNotEqual(plan.statements[0].method, "failure")

    def test_number_times_text_is_not_a_failure(self):
        plan = plan_for('shared["x"] = "ab" * 2\n', predict=False)
        self.assertNotEqual(plan.statements[0].method, "failure")


class Prediction(unittest.TestCase):
    def test_code_on_both_sides_decides(self):
        plan = plan_for("""
            print("start")
            shared["half"] = 9 // 2
            print(shared["half"])
        """)
        statement = plan.statements[1]
        self.assertEqual((statement.language, statement.method), ("python", "predicted"))
        self.assertIn("the code before it (line 1) is Python", statement.reasons[-1])
        self.assertIn("`// 2` divides by a number", statement.reasons[-1])
        self.assertTrue(plan.runnable)

    def test_every_prediction_is_reported_as_a_note(self):
        plan = plan_for('print("a")\nshared["half"] = 9 // 2\nprint("b")\n')
        notes = plan.notices
        self.assertEqual([(note.kind, note.line, note.severity) for note in notes], [("predicted", 2, "info")])
        self.assertIn("was predicted to be Python", notes[0].message)
        self.assertIn("Add a tag", notes[0].message)
        self.assertEqual(plan.errors, [])

    def test_javascript_context(self):
        plan = plan_for("""
            console.log("a");
            shared["same"] = shared["a"] == shared["b"]
            console.log("b");
        """)
        self.assertEqual(choices(plan)[1], ("javascript", "predicted"))

    def test_split_context_still_asks(self):
        plan = plan_for("""
            print("python")
            shared["half"] = 9 // 2
            console.log("javascript");
        """)
        self.assertEqual(plan.statements[1].status, "unresolved")
        self.assertIn("could not predict", plan.statements[1].reasons[-1])
        self.assertFalse(plan.runnable)

    def test_one_side_and_a_clue_is_enough(self):
        plan = plan_for('shared["count"] = 10 // 3\nprint(shared["count"])\n')
        self.assertEqual(choices(plan)[0], ("python", "predicted"))

    def test_one_side_without_a_clue_is_not_enough(self):
        plan = plan_for('shared["same"] = shared["a"] == shared["b"]\nprint("x")\n')
        self.assertEqual(plan.statements[0].status, "unresolved")

    def test_predictions_do_not_support_each_other(self):
        # Only statements decided by firmer means count as neighbours.
        plan = plan_for("""
            shared["a"] = 9 // 2
            shared["b"] = shared["x"] == shared["y"]
            print("end")
        """)
        # Line 1 is predicted (Python after it, and its `// 2` clue). Line 2
        # has only Python after it: line 1's prediction does not count as
        # support from before, so line 2 stays open.
        self.assertEqual(plan.statements[0].method, "predicted")
        self.assertEqual(plan.statements[1].status, "unresolved")

    def test_a_name_from_the_other_language_needs_no_prediction(self):
        # It used to be a conflict (`print` is Python's, `local` JavaScript's).
        # Now `local` can cross, so the firm names rule decides: no prediction.
        plan = plan_for("""
            print("a")
            const local = 7;
            print(local)
            print("b")
        """)
        self.assertFalse(plan.statements[2].conflict)
        self.assertEqual((plan.statements[2].language, plan.statements[2].method), ("python", "names"))

    def test_a_tag_overrides_a_prediction(self):
        plan = plan_for('print("a")\nshared["half"] = 9 // 2  // js\nprint("b")\n')
        self.assertEqual(choices(plan)[1], ("javascript", "tag"))

    def test_prediction_can_be_switched_off(self):
        plan = plan_for('print("a")\nshared["half"] = 9 // 2\nprint("b")\n', predict=False)
        self.assertEqual(plan.statements[1].status, "unresolved")

    def test_predicted_program_runs_with_the_predicted_meaning(self):
        from tests.helpers import run_text

        run = run_text("""
            print("splitting 90 four ways")
            shared["each"] = 90 // 4
            print(shared["each"])
        """)
        self.assertEqual((run.exit_code, run.stdout), (0, "splitting 90 four ways\n22\n"))

    def test_a_known_name_outweighs_position(self):
        # JavaScript used eval, so the firm name rule cannot rule it out; as a
        # prediction, `print` being built into Python still beats being
        # surrounded by JavaScript.
        plan = plan_for("""
            eval("var hidden = 1");  // js
            console.log("a");
            print("b")
            console.log("c");
        """)
        statement = plan.statements[2]
        self.assertEqual((statement.language, statement.method), ("python", "predicted"))
        self.assertIn("`print` is built into Python", statement.reasons[-1])

    def test_this_inside_a_class_does_not_switch_name_evidence_off(self):
        plan = plan_for("""
            class Box { constructor(v) { this.v = v; } }
            print("still clearly Python")
        """)
        self.assertEqual(choices(plan)[1], ("python", "names"))


class KeysMadeOfDigits(unittest.TestCase):
    """JavaScript lists such keys first, so who builds the record matters."""

    def test_a_record_with_one_is_not_the_same_in_both(self):
        for value in ('{"b": 1, "7": 2}', '[{"b": 1, "7": 2}]'):
            with self.subTest(value):
                plan = plan_for(f"""
                    console.log("start");
                    record = {value}
                    print(record)
                """)
                self.assertNotEqual(plan.statements[1].method, "equivalent", plan.statements[1].reasons)

    def test_a_record_without_one_still_is(self):
        plan = plan_for("""
            console.log("start");
            record = {"b": 1, "a7": 2}
            print(record)
        """)
        self.assertEqual(plan.statements[1].method, "equivalent", plan.statements[1].reasons)


class AttributeOfADictionary(unittest.TestCase):
    """`record.field = value` always fails in Python when `record` is a dictionary."""

    def last_statement(self, program):
        return plan_for(program).statements[-1]

    def test_it_is_javascript_right_after_the_dictionary(self):
        statement = self.last_statement("""
            user = {"name": "Asha"}
            user.age = 30;
        """)
        self.assertEqual((statement.language, statement.method), ("javascript", "failure"))
        self.assertIn("`user` holds a plain dictionary", statement.reasons[0])

    def test_several_in_a_row_and_other_plain_assignments_between(self):
        plan = plan_for("""
            user = {"name": "Asha", "visits": 0}
            limit = 5
            user.age = 30;
            user.visits += 1;
        """)
        self.assertEqual(choices(plan)[2:], [("javascript", "failure"), ("javascript", "failure")])

    def test_it_runs(self):
        from tests.helpers import run_text

        run = run_text("""
            user = {"name": "Asha", "visits": 0}
            user.age = 30;
            user.visits += 1;
            print(user["age"], user["visits"])
        """)
        self.assertEqual((run.exit_code, run.stdout), (0, "30 1\n"))

    def assert_rule_stays_out(self, program):
        statement = self.last_statement(program)
        self.assertNotEqual(statement.method, "failure", statement.reasons)

    def test_not_for_a_number_text_or_list(self):
        # JavaScript would silently drop these, so failing in Python proves nothing.
        for value in ("5", '"text"', "[1, 2]"):
            with self.subTest(value):
                self.assert_rule_stays_out(f"""
                    thing = {value}
                    thing.size = 3;
                """)

    def test_not_after_the_name_is_given_something_else(self):
        self.assert_rule_stays_out("""
            user = {"name": "Asha"}
            user = 7
            user.age = 30;
        """)

    def test_not_when_a_call_comes_between(self):
        # The function could have replaced `user` with an object of its own.
        self.assert_rule_stays_out("""
            class Box: pass
            def swap():
                global user
                user = Box()
            user = {"name": "Asha"}
            swap()
            user.age = 30;
        """)

    def test_not_for_a_name_a_language_already_has(self):
        # In JavaScript `process` is the running program, not this dictionary.
        self.assert_rule_stays_out("""
            process = {"name": "Asha"}
            process.age = 30;
        """)

    def test_a_comment_between_changes_nothing(self):
        plan = plan_for("""
            user = {"name": "Asha"}
            # how old
            user.age = 30;
        """)
        self.assertEqual(choices(plan)[-1], ("javascript", "failure"))

    def test_not_when_the_value_is_a_call(self):
        self.assert_rule_stays_out("""
            user = {"name": "Asha"}
            user.age = int("30")
        """)

    def test_an_entry_of_a_dictionary_means_the_same_in_both(self):
        plan = plan_for("""
            user = {"name": "Asha"}
            user.age = 30;
            user["city"] = "Pune";
            print(user["city"])
        """)
        self.assertEqual(plan.statements[2].method, "equivalent", plan.statements[2].reasons)
        self.assertTrue(plan.runnable)

    def assert_not_equivalent(self, program):
        # Between a JavaScript line and a Python line, so nothing else settles it.
        statement = plan_for(program).statements[-2]
        self.assertNotEqual(statement.method, "equivalent", statement.reasons)

    def test_an_entry_of_anything_else_does_not(self):
        cases = {
            "a list": 'user = [1, 2]\nuser["city"] = 3;\nprint(user)\n',
            "a number": 'user = 5\nuser["city"] = 3;\nprint(user)\n',
            "a key JavaScript would move to the front": 'user = {"a": 1}\nuser["7"] = 3;\nprint(user)\n',
            "a name nothing here gives a dictionary": 'user = dict()\nuser["city"] = 3;\nprint(user)\n',
            "a call in between": 'user = {"a": 1}\nprint(user)\nuser["city"] = 3;\nprint(user)\n',
        }
        for title, program in cases.items():
            with self.subTest(title):
                self.assert_not_equivalent(program)

    def test_a_header_still_decides(self):
        plan = plan_for("""
            user = {"name": "Asha"}
            [python]
            user.age = 30
        """)
        self.assertEqual(choices(plan)[-1], ("python", "header"))


class BigNumbers(unittest.TestCase):
    """The owner's choice (15 Dec 2026): a whole number too big for JavaScript
    stays JavaScript when the code around it is JavaScript, with a warning."""

    def test_a_big_number_runs_as_javascript_with_a_warning(self):
        from tests.helpers import run_text
        from omnic.errors import EXIT_OK
        run = run_text("""
            big = 9007199254740993
            console.log(big);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "9007199254740992\n"), run.failures)
        plan = plan_for("big = 9007199254740993\nconsole.log(big);\n")
        warnings = [problem for problem in plan.problems if problem.kind == "value"]
        self.assertEqual(len(warnings), 1, plan.problems)
        self.assertEqual((warnings[0].severity, warnings[0].line), ("warning", 1))
        self.assertIn("9007199254740992", warnings[0].message)
        self.assertIn("9007199254740993n", warnings[0].message)

    def test_exact_numbers_and_bigints_give_no_warning(self):
        plan = plan_for("console.log(9007199254740991, 2 ** 60, 1152921504606846976, 12345678901234567890n);\n")
        self.assertEqual([p for p in plan.problems if p.kind == "value"], [])

    def test_the_same_number_in_python_gives_no_warning(self):
        plan = plan_for("big = 9007199254740993\nprint(big)\n")
        self.assertEqual([p for p in plan.problems if p.kind == "value"], [])


if __name__ == "__main__":
    unittest.main()
