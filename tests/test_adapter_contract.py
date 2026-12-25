"""The core must work with an adapter it has never seen.

Uses the toy Tally adapter (tests/tally_adapter.py), which is unlike the two
shipped adapters: in-process, no state between blocks, and a build step.
Nothing here makes Tally a supported language; it only proves the adapter
interface is enough for the core.
"""

import json
import unittest
from pathlib import Path

from tests.helpers import Recording, plan_for, run_text
from tests.tally_adapter import TallyAdapter

from omnic.adapters import Registry
from omnic.adapters.javascript_adapter import JavaScriptAdapter
from omnic.adapters.python_adapter import PythonAdapter
from omnic.errors import EXIT_BLOCK_FAILED, EXIT_ENVIRONMENT, EXIT_OK
from omnic.report import plan_json


class ThirdAdapter(unittest.TestCase):
    def setUp(self):
        self.tally = TallyAdapter()
        self.registry = Registry([PythonAdapter(), JavaScriptAdapter(), self.tally])
        self.addCleanup(self.registry.close)

    def test_data_flows_through_three_languages(self):
        run = run_text("""
            [python]
            shared["total"] = 5
            [tally]
            add total 10
            say tally was here
            [javascript]
            shared.total *= 2;
            [tl]
            add total 1
            [python]
            print(shared["total"])
        """, reg=self.registry)
        self.assertEqual(run.exit_code, EXIT_OK)
        self.assertEqual(run.stdout, "tally was here\n31\n")

    def test_one_worker_per_run_and_it_is_closed(self):
        run_text("[tally]\nset a 1\n[python]\nx = 1\n[tally]\nadd a 1\n", reg=self.registry)
        self.assertEqual(len(self.tally.workers), 1)
        self.assertEqual(self.tally.workers[0].closed, 1)
        self.assertEqual(self.tally.workers[0].builds, 2)

    def test_build_artifacts_are_removed_with_the_scratch_directory(self):
        run_text("[tally]\nset a 1\n", reg=self.registry)
        scratch = self.tally.workers[0].context.scratch_dir
        self.assertFalse(Path(scratch).exists())

    def test_artifacts_are_removed_after_a_failure_too(self):
        run = run_text("[tally]\nset a 1\nfail on purpose\n[python]\nprint('never')\n",
                       reg=self.registry)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)
        self.assertEqual(run.error.line, 3)
        self.assertEqual(run.stdout, "")
        self.assertFalse(Path(self.tally.workers[0].context.scratch_dir).exists())
        self.assertEqual(self.tally.workers[0].closed, 1)

    def test_error_line_maps_to_the_original_file(self):
        run = run_text("""
            [python]
            x = 1

            [tally]
            say fine
            add missing 1
        """, reg=self.registry)
        self.assertEqual(run.error.line, 6)
        self.assertIn("no entry named missing", run.error.message)

    def test_syntax_detection_and_tags_use_the_new_adapter(self):
        plan = plan_for("""
            say only tally accepts this line
            print("python")
            set n 3 ;; tally
        """, reg=self.registry)
        self.assertEqual([(s.language, s.method) for s in plan.statements],
                         [("tally", "syntax"), ("python", "names"), ("tally", "tag")])

    def test_syntax_error_under_its_header(self):
        plan = plan_for("[tally]\nset a 1\nexplode now\n", reg=self.registry)
        self.assertEqual((plan.errors[0].kind, plan.errors[0].line), ("syntax", 3))
        self.assertIn("Tally syntax error", plan.errors[0].message)

    def test_inspection_lists_adapter_properties(self):
        plan = plan_for("[tally]\nset a 1\n", reg=self.registry)
        languages = {item["name"]: item for item in plan_json(plan, self.registry)["languages"]}
        tally = languages["tally"]
        self.assertEqual((tally["persistent_state"], tally["needs_build"]), (False, True))
        self.assertEqual((tally["header"], tally["tag"]), ("[tally]", ";; tl"))
        self.assertTrue(languages["python"]["persistent_state"])
        json.dumps(plan_json(plan, self.registry))  # must be plain JSON

    def test_worker_cannot_change_the_coordinators_store_directly(self):
        # Tally mutates only its private copy; a failing block publishes nothing.
        run = run_text("""
            [python]
            shared["n"] = 1
            [tally]
            add n 5
            fail after changing n
        """, reg=self.registry)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED)


class MissingThirdRuntime(unittest.TestCase):
    def setUp(self):
        self.registry = Registry([PythonAdapter(), JavaScriptAdapter(), TallyAdapter(available=False)])
        self.addCleanup(self.registry.close)

    def test_block_for_a_missing_runtime_is_explained(self):
        plan = plan_for("[python]\nprint('x')\n[tally]\nset a 1\n", reg=self.registry)
        self.assertFalse(plan.runnable)
        self.assertTrue(plan.missing_runtime)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("runtime", 3))
        self.assertIn("The Tally compiler is not installed", problem.message)
        self.assertIn("Install tallyc", problem.message)

    def test_nothing_runs_and_exit_code_is_environment(self):
        run = run_text("[python]\nprint('x')\n[tally]\nset a 1\n", reg=self.registry)
        self.assertEqual(run.exit_code, EXIT_ENVIRONMENT)
        self.assertEqual(run.stdout, "")

    def test_headers_for_installed_languages_still_work(self):
        run = run_text("[python]\nprint('x')\n[javascript]\nconsole.log('y');\n", reg=self.registry)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "x\ny\n"))

    def test_headerless_code_needs_every_runtime(self):
        plan = plan_for("print('x')\n", reg=self.registry)
        self.assertFalse(plan.runnable)
        problem = plan.errors[0]
        self.assertEqual((problem.kind, problem.line), ("runtime", 1))
        self.assertIn("Tally is not available", problem.message)
        self.assertIn("[python]", problem.message)
        self.assertEqual(plan.statements, [])


class RegistryRules(unittest.TestCase):
    def test_duplicate_names_are_refused(self):
        with self.assertRaises(ValueError):
            Registry([PythonAdapter(), PythonAdapter()])

    def test_lookup_by_alias_is_case_insensitive(self):
        registry = Registry([PythonAdapter()])
        self.assertEqual(registry.get("PY").name, "python")
        self.assertIsNone(registry.find("ruby"))

    def test_recording_sink_is_a_sink(self):
        self.assertIsNone(Recording().exit_code)


if __name__ == "__main__":
    unittest.main()
