"""Adversarial collection and input validation regressions, Dec 25."""
import itertools
import math
import unittest
from pathlib import Path

from tests.test_verify import Pair, floatt, intt, strt, mapt
from omnic.errors import UsageError, EXIT_DIFFERENT
from omnic.verify.compare import compare
from omnic.verify.contract import Rules
from omnic.verify_api import compare_cases, compare_groups, replay_case

class AdversarialCollections(unittest.TestCase):
    def test_distinct_nan_keys_are_not_collapsed_by_comparator(self):
        nan = floatt(math.nan)
        a = {"k":"map", "entries":[[nan,intt(1)],[nan,intt(1)]]}
        b = {"k":"map", "entries":[[nan,intt(1)]]}
        for left,right in [(a,b),(b,a)]:
            self.assertTrue(compare(left,right,Rules()).differences)

    def test_equivalent_keys_pair_once_even_in_wide_records(self):
        for n in (0,14,30):
            tail = [(f"key{i}",intt(i)) for i in range(n)]
            a = mapt(("\u00e9",intt(1)),("e\u0301",intt(1)),*tail)
            b = mapt(("\u00e9",intt(1)),*tail)
            rule = Rules(frozenset({"unicode_nfc_equal","key_order_ignored"}))
            self.assertTrue(compare(a,a,rule).equal)
            self.assertTrue(compare(a,b,rule).differences)

    def test_normalized_keys_with_different_values_can_reorder(self):
        for n in (0,14,30):
            tail = [(f"key{i}",intt(i)) for i in range(n)]
            a = mapt(("\u00e9",intt(1)),("e\u0301",intt(2)),*tail)
            b = mapt(("e\u0301",intt(2)),("\u00e9",intt(1)),*tail)
            rule = Rules(frozenset({"unicode_nfc_equal","key_order_ignored"}))
            self.assertTrue(compare(a,b,rule).equal)

    def test_opaque_key_is_incomplete_not_fabricated_missing_keys(self):
        a = {"k":"map","entries":[[{"k":"opaque","type":"function"},intt(1)]]}
        outcome = compare(a,a,Rules())
        self.assertTrue(outcome.unknown)
        self.assertFalse(outcome.differences)

    def test_tolerance_sets_have_order_independent_perfect_matching(self):
        rule = Rules(frozenset({"float_tolerance"}),absolute=1)
        for a in itertools.permutations([0.0,2.0]):
            for b in itertools.permutations([-1.0,1.0]):
                self.assertTrue(compare({"k":"set","items":[floatt(x) for x in a]},
                                        {"k":"set","items":[floatt(x) for x in b]},rule).equal)

    def test_real_worker_nan_result_diff_is_replayed(self):
        pair = Pair(self,'def f(): return {float("nan"):1,float("nan"):1}',
                    'export const f = () => new Map([[NaN,1]]);',[{"args":[]}])
        code,text,report = pair.run()
        self.assertEqual(code,EXIT_DIFFERENT,text)
        self.assertEqual(report["inputs"]["different"],1)
        group = [{"id":"g","left":pair.left,"right":pair.right,
                  "cases":[{"id":"x","function":"f","args":[]}]}]
        row, = compare_groups(group)
        self.assertEqual(row["status"],"different")
        self.assertEqual(replay_case(group,"g","x"),row)

    def test_raw_huge_integer_input_is_friendly_usage_error(self):
        folder = Path(__file__).resolve().parents[1]/"src"/"omnic"/"verify"/"selftest"
        with self.assertRaises(UsageError):
            compare_cases(folder/"pair.py",folder/"pair.mjs",
                         [{"id":"x","function":"identity","args":[10**5000]}])

    def test_huge_timeout_is_friendly_usage_error(self):
        with self.assertRaises(UsageError):
            compare_cases("unused.py","unused.mjs",[],timeout=10**400)


class StageTwoRegressions(unittest.TestCase):
    def test_strict_integer_set_difference_does_not_scan_all_pairs(self):
        from unittest.mock import patch
        import omnic.verify.compare as comparison
        n = 100
        a = {"k": "set", "items": [intt(i) for i in range(n)]}
        b = {"k": "set", "items": [intt(i) for i in range(n-1)] + [intt(n)]}
        with patch.object(comparison, "compare", wraps=compare) as probes:
            self.assertTrue(compare(a, b, Rules()).differences)
        self.assertLessEqual(probes.call_count, 5*n)

    def test_ordered_equivalent_key_may_omit_optional_entry_once(self):
        rule = Rules(frozenset({"unicode_nfc_equal", "missing_equals_null"}))
        for tail_size in (0, 20):
            tail = [(f"x{i}", intt(i)) for i in range(tail_size)]
            a = mapt(("\u00e9", {"k": "none"}), ("e\u0301", intt(1)), *tail)
            b = mapt(("\u00e9", intt(1)), *tail)
            for left, right in ((a, b), (b, a)):
                self.assertTrue(compare(left, right, rule).equal)

    def test_ordered_collision_does_not_hide_a_real_key_order_difference(self):
        rule = Rules(frozenset({"unicode_nfc_equal", "missing_equals_null"}))
        a = mapt(("\u00e9", {"k": "none"}), ("e\u0301", intt(1)), ("x", intt(2)))
        b = mapt(("x", intt(2)), ("\u00e9", intt(1)))
        for left, right in ((a, b), (b, a)):
            self.assertTrue(compare(left, right, rule).differences)

    def test_ordered_collision_does_not_hide_present_absent_kind_difference(self):
        rule = Rules(frozenset({"unicode_nfc_equal", "missing_equals_null"}))
        a = mapt(("\u00e9", {"k": "none"}), ("e\u0301", intt(1)))
        b = mapt(("\u00e9", {"k": "undefined"}), ("e\u0301", intt(1)))
        for left, right in ((a, b), (b, a)):
            self.assertTrue(compare(left, right, rule).differences)

    def test_ordered_optional_collision_reports_unknown_when_only_possible(self):
        rule = Rules(frozenset({"unicode_nfc_equal", "missing_equals_null"}))
        a = mapt(("\u00e9", {"k": "none"}), ("e\u0301", {"k": "opaque", "type": "function"}))
        b = mapt(("\u00e9", intt(1)))
        for left, right in ((a, b), (b, a)):
            outcome = compare(left, right, rule)
            self.assertTrue(outcome.unknown)
            self.assertFalse(outcome.differences)

    def test_nonnull_collision_does_not_build_a_dummy_entry_graph(self):
        from unittest.mock import patch
        import omnic.verify.compare as comparison
        rule = Rules(frozenset({"unicode_nfc_equal", "key_order_ignored", "missing_equals_null"}))
        tail = [(f"x{i}", intt(i)) for i in range(64)]
        a = mapt(("\u00e9", intt(1)), ("e\u0301", intt(2)), *tail)
        b = mapt(("e\u0301", intt(2)), ("\u00e9", intt(1)), *tail)
        with patch.object(comparison, "_perfect_matching", wraps=comparison._perfect_matching) as solver:
            self.assertTrue(compare(a, b, rule).equal)
        self.assertTrue(all(call.args[1] <= len(a["entries"]) for call in solver.call_args_list))


class StageTwoTimeoutRegressions(unittest.TestCase):
    def test_huge_cli_timeout_rejected_before_starting_selftest(self):
        from unittest.mock import patch
        from tests.test_verify import run
        from omnic.errors import EXIT_USAGE
        from omnic import verify_cli
        with patch.object(verify_cli, "_self_test", return_value=0) as selftest:
            code, text = run(["verify", "--self-test", "--timeout", "1e308"])
        self.assertEqual(code, EXIT_USAGE, text)
        self.assertIn("timeout", text)
        selftest.assert_not_called()

    def test_huge_record_timeout_rejected_before_replay(self):
        from unittest.mock import patch
        from tests.test_verify import run
        from omnic.errors import EXIT_USAGE
        from omnic import verify_cli
        for timeout in (10**400, 1e308):
            record = {"format": 2, "left": {"file": "left.py"},
                      "right": {"file": "right.mjs"}, "timeout": timeout,
                      "findings": [{"id": "F1"}]}
            with (patch.object(verify_cli.records, "read_findings", return_value=record),
                  patch.object(verify_cli, "side_for"),
                  patch.object(verify_cli, "replay") as replay):
                code, text = run(["verify", "--replay", "case.json", "--finding", "F1"])
            self.assertEqual(code, EXIT_USAGE, text)
            self.assertIn("timeout", text)
            replay.assert_not_called()

    def test_zero_timeout_still_accepted_by_legacy_verifier_cli(self):
        from unittest.mock import patch
        from tests.test_verify import run
        from omnic.errors import EXIT_OK
        from omnic import verify_cli
        with patch.object(verify_cli, "_self_test", return_value=EXIT_OK) as selftest:
            self.assertEqual(run(["verify", "--self-test", "--timeout", "0"])[0], EXIT_OK)
        selftest.assert_called_once()
