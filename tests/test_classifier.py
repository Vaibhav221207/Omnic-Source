"""The optional classifier layer.

No test here contacts a service. Classifiers are simulated: either an object
in this process or a small local script used as the classifier command.
"""

import json
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from tests.helpers import plan_for, run_cli

from omnic import classifier as classifier_module
from omnic.classifier import (
    ClassifyRequest,
    ClassifyResult,
    CommandClassifier,
    parse_answer,
    split_command,
)
from omnic.cli import _classifier, build_parser
from omnic.detect import CLASSIFIER_MAX_REQUESTS
from omnic.errors import ClassifierError, UsageError

AMBIGUOUS = 'shared["count"] = 7 // 2\n'


class Simulated:
    """Stands in for a classifier and records what it was asked."""

    name = "simulated"

    def __init__(self, language="python", confidence=0.95, error=None):
        self.language, self.confidence, self.error = language, confidence, error
        self.requests = []

    def classify(self, request):
        self.requests.append(request)
        if self.error:
            raise ClassifierError(self.error)
        return ClassifyResult(self.language, self.confidence)


class ClassifierLayer(unittest.TestCase):
    def test_confident_answer_is_accepted_and_labelled(self):
        fake = Simulated("python", 0.93)
        plan = plan_for(AMBIGUOUS, classifier=fake)
        statement = plan.statements[0]
        self.assertEqual((statement.language, statement.method), ("python", "classifier"))
        self.assertEqual(statement.classifier_confidence, 0.93)
        self.assertIn("not a measured accuracy", statement.reasons[-1])
        self.assertTrue(plan.runnable)

    def test_low_confidence_leaves_it_unresolved(self):
        plan = plan_for(AMBIGUOUS, classifier=Simulated("python", 0.6))
        self.assertEqual(plan.statements[0].status, "unresolved")
        self.assertIn("below", " ".join(plan.statements[0].reasons))
        self.assertFalse(plan.runnable)

    def test_answer_outside_the_candidates_is_ignored(self):
        plan = plan_for(AMBIGUOUS, classifier=Simulated("ruby", 0.99))
        self.assertEqual(plan.statements[0].status, "unresolved")
        self.assertIn("not one of the candidates", " ".join(plan.statements[0].reasons))

    def test_service_failure_leaves_it_unresolved(self):
        plan = plan_for(AMBIGUOUS, classifier=Simulated(error="rate limit reached"))
        self.assertEqual(plan.statements[0].status, "unresolved")
        self.assertIn("rate limit reached", " ".join(plan.statements[0].reasons))
        self.assertFalse(plan.runnable)

    def test_not_asked_when_local_layers_decide(self):
        fake = Simulated()
        plan = plan_for("""
            [python]
            x = 1
            [auto]
            print(x) # py
            console.log("syntax or names decide this");
            const local = 7;
            shared["answer"] = local
        """, classifier=fake)
        self.assertTrue(plan.runnable)
        self.assertEqual(fake.requests, [])

    def test_cannot_override_explicit_or_local_evidence(self):
        fake = Simulated("javascript", 0.99)
        plan = plan_for('print("python by names")\nvalue = 1 # py\n', classifier=fake)
        self.assertEqual([s.language for s in plan.statements], ["python", "python"])
        self.assertEqual(fake.requests, [])

    def test_not_asked_about_a_name_that_can_cross(self):
        # `print` is Python's and `local` can come from JavaScript, so the
        # names rule decides and nothing is sent to a classifier.
        fake = Simulated()
        plan = plan_for("const local = 7;\nprint(local)\n", classifier=fake)
        self.assertEqual(fake.requests, [])
        self.assertTrue(plan.runnable)

    def test_request_holds_the_statement_candidates_and_nearby_statements_only(self):
        fake = Simulated()
        plan_for("""
            print("before")
            shared["count"] = 7 // 2
            console.log("after");
        """, classifier=fake)
        request = fake.requests[0]
        self.assertEqual(request.statement, 'shared["count"] = 7 // 2')
        self.assertEqual(request.line, 2)
        self.assertEqual(request.candidates, ("python", "javascript"))
        self.assertEqual(request.before, (('print("before")', "python"),))
        self.assertEqual(request.after, (('console.log("after");', "javascript"),))
        sent = json.loads(request.to_json())
        self.assertEqual(sent["schema"], "omnic.classify/1")
        self.assertNotIn("file", sent)

    def test_request_limit(self):
        fake = Simulated("python", 0.99)
        lines = "".join(f'shared["k{i}"] = {i} // 2\n' for i in range(CLASSIFIER_MAX_REQUESTS + 3))
        plan = plan_for(lines, classifier=fake, predict=False)
        self.assertEqual(len(fake.requests), CLASSIFIER_MAX_REQUESTS)
        self.assertEqual(sum(s.status == "unresolved" for s in plan.statements), 3)
        self.assertIn("limit", " ".join(plan.statements[-1].reasons))

    def test_permissive_still_guesses_after_a_failed_classifier(self):
        plan = plan_for(AMBIGUOUS, classifier=Simulated(error="offline"), permissive=True)
        self.assertEqual(plan.statements[0].method, "guess")


class Answers(unittest.TestCase):
    def test_valid_answer(self):
        self.assertEqual(parse_answer('{"language": "Python", "confidence": 1}'),
                         ClassifyResult("python", 1.0))

    def test_malformed_answers(self):
        for text in ["", "not json", "[]", '{"language": "python"}',
                     '{"language": 5, "confidence": 0.9}',
                     '{"language": "python", "confidence": "high"}',
                     '{"language": "python", "confidence": 1.5}',
                     '{"language": "python", "confidence": true}']:
            with self.subTest(text=text), self.assertRaises(ClassifierError):
                parse_answer(text)

    def test_split_command(self):
        self.assertEqual(split_command('python "my script.py" --flag'),
                         ["python", "my script.py", "--flag"])
        with self.assertRaises(UsageError):
            split_command("   ")


class CommandBased(unittest.TestCase):
    """A local script plays the part of a classifier program."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.log = Path(self.folder.name) / "requests.log"

    def script(self, body):
        path = Path(self.folder.name) / "fake_classifier.py"
        path.write_text(textwrap.dedent(f"""
            import json, sys
            request = json.loads(sys.stdin.read())
            with open({str(self.log)!r}, "a", encoding="utf-8") as log:
                log.write(json.dumps(request) + "\\n")
        """) + textwrap.dedent(body), encoding="utf-8")
        return f'"{sys.executable}" "{path}"'

    def request(self):
        return ClassifyRequest(statement="x = 1", line=1, candidates=("python", "javascript"))

    def test_command_answer_is_used(self):
        command = self.script('print(json.dumps({"language": "javascript", "confidence": 0.9}))')
        result = CommandClassifier(command).classify(self.request())
        self.assertEqual(result, ClassifyResult("javascript", 0.9))
        logged = json.loads(self.log.read_text(encoding="utf-8"))
        self.assertEqual(logged["statement"], "x = 1")

    def test_command_failure(self):
        command = self.script('sys.stderr.write("quota exceeded\\n"); sys.exit(3)')
        with self.assertRaises(ClassifierError) as caught:
            CommandClassifier(command).classify(self.request())
        self.assertIn("exit code 3", str(caught.exception))
        self.assertIn("quota exceeded", str(caught.exception))

    def test_command_garbage(self):
        with self.assertRaises(ClassifierError):
            CommandClassifier(self.script('print("<html>502</html>")')).classify(self.request())

    def test_command_not_found(self):
        with self.assertRaises(ClassifierError) as caught:
            CommandClassifier("definitely-not-a-program-xyz").classify(self.request())
        self.assertIn("not found", str(caught.exception))

    def test_command_timeout(self):
        command = self.script("import time; time.sleep(30)")
        with mock.patch.object(classifier_module, "TIMEOUT_SECONDS", 1.0):
            with self.assertRaises(ClassifierError) as caught:
                CommandClassifier(command).classify(self.request())
        self.assertIn("did not answer", str(caught.exception))

    # ----- through the real command line -----

    def test_cli_uses_the_command_only_when_asked(self):
        command = self.script('print(json.dumps({"language": "python", "confidence": 0.99}))')
        program = AMBIGUOUS + 'print(shared["count"])\n'

        default = run_cli("run", "FILE", "--no-predict", text=program)
        self.assertEqual(default.returncode, 3)
        self.assertFalse(self.log.exists())

        opted_in = run_cli("run", "FILE", "--no-predict", "--classifier-command", command, text=program)
        self.assertEqual((opted_in.returncode, opted_in.stdout), (0, "[python] 3\n"))
        self.assertTrue(self.log.exists())

    def test_offline_wins_over_the_command(self):
        command = self.script('print(json.dumps({"language": "python", "confidence": 0.99}))')
        result = run_cli("run", "FILE", "--classifier-command", command, "--offline", text=AMBIGUOUS)
        self.assertEqual(result.returncode, 3)
        self.assertFalse(self.log.exists())
        inspected = run_cli("inspect", "FILE", "--classifier-command", command, "--offline",
                            text=AMBIGUOUS)
        self.assertEqual(inspected.returncode, 3)
        self.assertFalse(self.log.exists())

    def test_failing_command_stops_before_any_side_effect(self):
        marker = Path(self.folder.name) / "marker.txt"
        command = self.script("sys.exit(1)")
        program = f'open({str(marker)!r}, "w").write("ran")\n' + AMBIGUOUS
        result = run_cli("run", "FILE", "--no-predict", "--classifier-command", command, text=program)
        self.assertEqual(result.returncode, 3)
        self.assertFalse(marker.exists())
        self.assertIn("no usable answer", result.stderr)


class OptIn(unittest.TestCase):
    def test_environment_variables_alone_enable_nothing(self):
        keys = {"OPENROUTER_API_KEY": "k", "TYPESAFE_API_KEY": "k", "OPENAI_API_KEY": "k",
                "ANTHROPIC_API_KEY": "k", "OMNIC_CLASSIFIER_COMMAND": "python"}
        with mock.patch.dict(os.environ, keys):
            args = build_parser().parse_args(["run", "x.poly"])
            self.assertIsNone(_classifier(args))
            args = build_parser().parse_args(["inspect", "x.poly"])
            self.assertIsNone(_classifier(args))

    def test_offline_flag_disables_the_option(self):
        args = build_parser().parse_args(
            ["run", "x.poly", "--classifier-command", "python c.py", "--offline"])
        self.assertIsNone(_classifier(args))

    def test_core_modules_do_not_import_network_code(self):
        # The runner has no HTTP client at all; a classifier is always a
        # separate program the user chose.
        for name in ("omnic.cli", "omnic.detect", "omnic.classifier", "omnic.engine",
                     "omnic.plan", "omnic.procworker"):
            source = Path(sys.modules[name].__file__).read_text(encoding="utf-8")
            for forbidden in ("urllib", "http.client", "socket", "requests", "httpx"):
                self.assertNotIn(f"import {forbidden}", source, f"{name} imports {forbidden}")


if __name__ == "__main__":
    unittest.main()
