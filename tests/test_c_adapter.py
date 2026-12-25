"""The C adapter: header-only, compiled with gcc, one program per block.

These tests need gcc. They are skipped, with a message, when it is missing.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

from tests.helpers import pid_alive, plan_for, registry, run_cli, run_text

from omnic.adapters.c_adapter import CAdapter, build_source
from omnic.errors import EXIT_BLOCK_FAILED, EXIT_ENVIRONMENT, EXIT_NOT_RUNNABLE, EXIT_OK, EXIT_TIMEOUT
from omnic.report import plan_json

HAVE_GCC = CAdapter().find_runtime().available
needs_gcc = unittest.skipUnless(HAVE_GCC, "gcc is not installed; C tests skipped")


@needs_gcc
class RunningC(unittest.TestCase):
    def test_data_flows_python_to_c_to_javascript(self):
        run = run_text("""
            [python]
            shared["readings"] = [18.5, 21.0, 19.5, 24.0]
            shared["label"] = "héllo ☃"

            [c]
            #include <stdio.h>
            size_t n = shared_len("readings");
            double total = 0;
            for (size_t i = 0; i < n; i++) total += shared_num_at("readings", i);
            printf("C saw %zu readings: %s\\n", n, shared_str("label"));
            shared_set_num("mean", total / n);
            long long counts[] = {1, 2, 3};
            shared_set_int_list("counts", counts, 3);
            const char *words[] = {"from", "C"};
            shared_set_str_list("words", words, 2);
            shared_set_bool("checked", 1);
            shared_set_null("nothing");

            [javascript]
            console.log(shared.mean, shared.counts.join("+"), shared.words.join(" "), shared.checked, shared.nothing);
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "C saw 4 readings: héllo ☃\n20.75 1+2+3 from C true null\n")
        languages = [language for language, _, _ in run.outputs]
        self.assertEqual(list(dict.fromkeys(languages)), ["c", "javascript"])  # C may print in pieces

    def test_untouched_entries_pass_through_exactly(self):
        run = run_text("""
            [python]
            shared["nested"] = {"keep": [1, {"deep": True}], "text": "a\\"b\\\\c\\n"}
            shared["float"] = 5.0
            shared["big"] = 9007199254740991
            shared["tiny"] = 1e-7
            [c]
            shared_set_int("touched", 1);
            [python]
            print(shared["nested"] == {"keep": [1, {"deep": True}], "text": "a\\"b\\\\c\\n"})
            print(type(shared["float"]).__name__, shared["big"], shared["tiny"], shared["touched"])
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "True\nfloat 9007199254740991 1e-07 1\n")

    def test_reading_and_writing_scalars(self):
        run = run_text("""
            [python]
            shared.update({"n": 41, "x": 2.5, "flag": False, "s": "abc", "none": None})
            [c]
            shared_set_int("n", shared_int("n") + 1);
            shared_set_num("x", shared_num("x") * 2);
            shared_set_bool("flag", !shared_bool("flag"));
            shared_set_int("has_s", shared_has("s"));
            shared_set_int("has_q", shared_has("q"));
            shared_set_int("none_is_null", shared_is_null("none"));
            shared_delete("s");
            [python]
            print(shared)
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, "{'n': 42, 'x': 5.0, 'flag': True, 'none': None, 'has_s': 1, 'has_q': 0, 'none_is_null': 1}\n")

    def test_nested_records_by_path(self):
        run = run_text("""
            [python]
            shared["config"] = {"name": "demo", "sizes": [1, 2.5, 3], "flags": {"on": True}, "a/b": 4}
            [c]
            #include <stdio.h>
            printf("%s %lld %g %d %lld\\n", shared_path_str("/config/name"),
                   shared_path_int("/config/sizes/0"), shared_path_num("/config/sizes/1"),
                   shared_path_bool("/config/flags/on"), shared_path_int("/config/a~1b"));
            printf("%zu items, %zu keys, first key %s\\n", shared_path_len("/config/sizes"),
                   shared_path_len("/config"), shared_path_key("/config", 0));
            printf("has %d %d %d\\n", shared_path_has("/config/sizes/2"),
                   shared_path_has("/config/sizes/9"), shared_path_has("/nothing/here"));
            shared_path_set_int("/config/sizes/0", 10);
            shared_path_set_num("/config/sizes/3", 0.5);
            shared_path_set_str("/config/name", "changed");
            shared_path_new_record("/config/extra");
            shared_path_new_list("/config/extra/items");
            shared_path_set_bool("/config/extra/items/0", 1);
            shared_path_set_null("/config/extra/none");
            shared_path_delete("/config/flags");
            shared_path_delete("/config/missing");
            [python]
            print(shared["config"])
        """)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, (
            "demo 1 2.5 1 4\n"
            "3 items, 4 keys, first key name\n"
            "has 1 0 0\n"
            "{'name': 'changed', 'sizes': [10, 2.5, 3, 0.5], 'a/b': 4, "
            "'extra': {'items': [True], 'none': None}}\n"
        ))

    def test_path_errors_name_the_place(self):
        cases = [
            ('shared_path_int("/cfg/sizes/5");', 'shared["cfg"]["sizes"][5] does not exist; the list has 2 items.'),
            ('shared_path_str("/cfg/sizes/0");', 'shared["cfg"]["sizes"][0] is a number, not text.'),
            ('shared_path_int("/cfg/missing/x");', 'shared["cfg"]["missing"] does not exist.'),
            ('shared_path_set_int("/cfg/sizes/7", 1);', 'past the end of a list with 2 items'),
            ('shared_path_int("cfg");', "A shared path starts with /"),
            ('shared_path_int("/cfg/sizes/first");', "a list position must be a whole number"),
        ]
        for code, expected in cases:
            with self.subTest(code=code):
                run = run_text('[python]\nshared["cfg"] = {"sizes": [1, 2]}\n[c]\n' + code + "\n")
                self.assertEqual((run.error.kind, run.error.line), ("shared", 4))
                self.assertIn(expected, run.error.message)

    def test_no_state_between_c_blocks(self):
        plan = plan_for("""
            [c]
            int kept = 5;
            [c]
            shared_set_int("kept", kept);
        """)
        self.assertFalse(plan.runnable)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("syntax", 4))
        self.assertIn("kept", problem.message)

    def test_functions_inside_a_block(self):
        # gcc accepts nested functions (a GNU extension).
        run = run_text("""
            [c]
            int square(int value) { return value * value; }
            shared_set_int("nine", square(3));
            [python]
            print(shared["nine"])
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "9\n"), run.failures)


@needs_gcc
class CErrors(unittest.TestCase):
    def test_compile_error_is_found_before_anything_runs(self):
        with tempfile.TemporaryDirectory() as folder:
            marker = Path(folder) / "marker.txt"
            run = run_text(f"""
                [python]
                open({str(marker)!r}, "w").write("ran")
                [c]
                int x = 1;
                x = = 2;
            """)
            self.assertEqual(run.exit_code, EXIT_NOT_RUNNABLE)
            self.assertFalse(marker.exists())
        problem = run.not_runnable_plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("syntax", 5))
        self.assertIn("C syntax error", problem.message)

    def test_wrong_type_names_the_entry_and_line(self):
        run = run_text("""
            [python]
            shared["n"] = "seven"
            [c]
            #include <stdio.h>
            printf("before\\n");
            long long n = shared_int("n");
            [python]
            print("never")
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertEqual(run.stdout, "before\n")
        self.assertEqual((run.error.kind, run.error.line), ("shared", 6))
        self.assertEqual(run.error.message, 'shared["n"] is text, not a number.')

    def test_missing_entry(self):
        run = run_text('[c]\nshared_num("absent");\n')
        self.assertEqual((run.error.kind, run.error.line), ("shared", 2))
        self.assertIn('shared["absent"] does not exist', run.error.message)

    def test_list_index_out_of_range(self):
        run = run_text('[python]\nshared["xs"] = [1]\n[c]\nshared_int_at("xs", 3);\n')
        self.assertIn("has 1 items; there is no item 3", run.error.message)
        self.assertEqual(run.error.line, 4)

    def test_values_that_cannot_be_shared(self):
        for code, expected in [
            ("shared_set_num(\"x\", 0.0 / 0.0);", "only finite numbers"),
            ("shared_set_int(\"x\", 9007199254740993LL);", "whole-number range"),
            ("shared_set_str(\"x\", \"\\xff\");", "not valid UTF-8"),
        ]:
            with self.subTest(code=code):
                run = run_text("[c]\n" + code + "\n")
                self.assertEqual((run.error.kind, run.error.line), ("shared", 2))
                self.assertIn(expected, run.error.message)

    def test_link_error_is_reported(self):
        run = run_text("""
            [c]
            extern int not_defined_anywhere(void);
            shared_set_int("x", not_defined_anywhere());
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("not_defined_anywhere", run.error.message)

    def test_crash(self):
        run = run_text("""
            [c]
            int *nothing = 0;
            *nothing = 1;
            [python]
            print("never")
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("crashed: an access violation", run.error.message)
        self.assertEqual(run.error.line, 3)  # the exact line, not the block's first line
        self.assertEqual(run.stdout, "")

    def test_crash_inside_a_function_names_it(self):
        run = run_text("""
            [c]
            #include <stdio.h>
            void fill(int *target) {
              target[0] = 7;
            }
            printf("before\\n");
            fill(0);
        """)
        self.assertEqual((run.error.line, run.stdout), (4, "before\n"))
        self.assertIn("in the function fill()", run.error.message)

    def test_crash_inside_a_library_falls_back_to_the_block(self):
        run = run_text("""
            [c]
            #include <string.h>
            const char *nothing = 0;
            shared_set_int("n", (long long)strlen(nothing));
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertIn("crashed", run.error.message)
        self.assertIn("not known", run.error.message)
        self.assertEqual(run.error.line, 2)

    def test_blocks_may_include_windows_h(self):
        run = run_text("""
            [c]
            #include <windows.h>
            shared_set_int("pid_known", GetCurrentProcessId() > 0);
            int *nothing = NULL;
            *nothing = 1;
        """)
        self.assertEqual(run.error.line, 5)

    @unittest.skipUnless(sys.platform == "win32", "Windows crash windows only")
    def test_a_crash_never_opens_a_windows_error_window(self):
        # Windows opens an "Application Error" window for a crash unless the
        # program turns it off; that window waits for a click and stalls the run.
        # Programs inherit the setting, so first turn the windows back on here,
        # as on a user's machine, and restore it afterwards.
        import ctypes
        kernel32 = ctypes.windll.kernel32
        before = kernel32.SetErrorMode(0)
        self.addCleanup(kernel32.SetErrorMode, before)
        run = run_text("""
            [c]
            #include <stdio.h>
            #include <windows.h>
            printf("%u\\n", GetErrorMode() & 3u);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "3\n"))

    def test_exit_with_status(self):
        run = run_text("[c]\n#include <stdlib.h>\nexit(3);\n[python]\nprint('never')\n")
        self.assertEqual((run.exit_code, run.error.kind), (EXIT_BLOCK_FAILED, "exit"))
        self.assertIn("status 3", run.error.message)

    def test_timeout_stops_the_program(self):
        run = run_text("""
            [c]
            #include <stdio.h>
            #include <windows.h>
            printf("%lu\\n", (unsigned long)GetCurrentProcessId());
            for (;;) {}
        """, timeout=8.0)
        self.assertEqual(run.exit_code, EXIT_TIMEOUT)
        self.assertFalse(pid_alive(int(run.stdout.split()[0])))

    def test_build_files_are_removed(self):
        seen = {}
        from omnic import engine

        original = engine.tempfile.mkdtemp

        def remember(*args, **kwargs):
            seen["path"] = original(*args, **kwargs)
            return seen["path"]

        engine.tempfile.mkdtemp = remember
        try:
            run = run_text('[c]\nshared_set_int("x", 1);\n[c]\nshared_set_int("y", 2);\n')
        finally:
            engine.tempfile.mkdtemp = original
        self.assertEqual(run.exit_code, EXIT_OK)
        self.assertFalse(Path(seen["path"]).exists())


class HeaderOnly(unittest.TestCase):
    def test_c_is_not_a_candidate_for_unlabelled_lines(self):
        plan = plan_for('print("x")\nconsole.log("y");\n')
        for statement in plan.statements:
            self.assertNotIn("c", statement.analyses)

    def test_slash_slash_c_is_not_a_tag(self):
        plan = plan_for("""
            c = 2
            half = 7 // c
            print(half)
        """)
        self.assertEqual(plan.statements[1].tag, None)
        self.assertNotEqual(plan.statements[1].language, "c")

    def test_inspection_reports_c_as_header_only(self):
        plan = plan_for("[c]\nint x = 1;\n")
        languages = {item["name"]: item for item in plan_json(plan, registry())["languages"]}
        c = languages["c"]
        self.assertEqual((c["detectable"], c["tag"], c["header"]), (False, None, "[c]"))
        self.assertEqual((c["persistent_state"], c["needs_build"]), (False, True))
        self.assertTrue(languages["python"]["detectable"])

    def test_build_source_maps_lines(self):
        source = build_source('#include <stdio.h>\nprintf("x");', "D:\\a b\\p.poly", 10)
        self.assertIn('#line 10 "D:\\\\a b\\\\p.poly"\n#include <stdio.h>', source)
        self.assertIn('#line 10 "D:\\\\a b\\\\p.poly"\n\nprintf("x");', source)


class MissingCompiler(unittest.TestCase):
    ENV = {"OMNIC_CC": "definitely-not-gcc-xyz"}

    def test_doctor_stays_ok_and_explains(self):
        result = run_cli("doctor", "--json", env=self.ENV)
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, 0)
        self.assertTrue(report["ok"])
        self.assertFalse(report["all_available"])
        c = next(item for item in report["languages"] if item["name"] == "c")
        self.assertFalse(c["available"])
        self.assertIn("could not be run", c["problem"])
        text = run_cli("doctor", env=self.ENV).stdout
        self.assertIn("[missing] C", text)
        self.assertIn("Python and JavaScript are ready", text)

    def test_other_languages_still_run(self):
        result = run_cli("run", "FILE", env=self.ENV, text='print("still fine")\nconsole.log("yes");\n')
        self.assertEqual((result.returncode, result.stdout), (0, "[python] still fine\n[javascript] yes\n"))

    def test_c_block_stops_before_anything_runs(self):
        result = run_cli("run", "FILE", env=self.ENV, text='[python]\nprint("never")\n[c]\nint x = 1;\n')
        self.assertEqual((result.returncode, result.stdout), (EXIT_ENVIRONMENT, ""))
        self.assertIn("This C block cannot run", result.stderr)
        self.assertIn("OMNIC_CC", result.stderr)


@needs_gcc
class CExample(unittest.TestCase):
    def test_gcc_found(self):
        status = CAdapter().find_runtime()
        self.assertTrue(status.available)
        self.assertRegex(status.version, r"^\d+(\.\d+)*$")
        self.assertTrue(shutil.which(status.executable) or os.path.exists(status.executable))


if __name__ == "__main__":
    unittest.main()
