import unittest

from omnic.errors import EXIT_DIFFERENT
from tests.test_verify import Pair, run


class ShrinkIsolation(unittest.TestCase):
    def test_later_batch_calls_cannot_create_a_false_shrunk_input(self):
        pair = Pair(self, "def f(n):\n    return n\n",
                    "let count=0; export function f(n) { count++; "
                    "return n + ((count === 1 && n === 8) || (count > 2 && n === 0) ? 1 : 0); }",
                    [{"args": [8]}, {"args": [42]}])
        code, text, baseline = pair.run("--max-shrink", "0")
        self.assertEqual(code, EXIT_DIFFERENT, text)
        code, text, result = pair.run("--max-shrink", "20")
        self.assertEqual(code, EXIT_DIFFERENT, text)
        self.assertEqual(result["inputs"], baseline["inputs"])
        [finding] = pair.findings()
        self.assertEqual(finding["input"], [8])
        code, text = run(["verify", "--replay", str(pair.out / "findings.json"), "--finding", "F1"])
        self.assertEqual(code, EXIT_DIFFERENT, text)

    def test_shrink_candidates_and_replay_start_from_the_original_prefix(self):
        pair = Pair(self, "def f(n):\n    return n\n",
                    "let count=0; export function f(n) { count++; "
                    "return n + (count === 2 && n > 0 ? 1 : 0); }",
                    [{"args": [2]}, {"args": [8]}, {"args": [42]}])
        code, text, result = pair.run("--max-shrink", "20")
        self.assertEqual(code, EXIT_DIFFERENT, text)
        self.assertEqual(result["inputs"]["same"], 2)
        [finding] = pair.findings()
        self.assertEqual(finding["original_input"], [8])
        self.assertEqual(finding["input"], [1])
        code, text = run(["verify", "--replay", str(pair.out / "findings.json"), "--finding", "F1"])
        self.assertEqual(code, EXIT_DIFFERENT, text)

    def test_default_keeps_original_input_without_extra_probes(self):
        pair = Pair(self, "def f(n):\n    return n\n",
                    "let count=0; export function f(n) { count++; "
                    "return n + (count === 2 && n > 0 ? 1 : 0); }",
                    [{"args": [2]}, {"args": [8]}, {"args": [42]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_DIFFERENT, text)
        self.assertEqual(summary["incomplete"], [])
        [finding] = pair.findings()
        self.assertEqual(finding["input"], [8])
        self.assertEqual(finding["shrink_tries"], 0)
        self.assertFalse(finding["shrunk"])
        self.assertFalse(finding["shrink_requested"])
        self.assertIn("Original input (shrinking off)", (pair.out / "report.html").read_text(encoding="utf-8"))
        code, text = run(["verify", "--replay", str(pair.out / "findings.json"), "--finding", "F1"])
        self.assertEqual(code, EXIT_DIFFERENT, text)
