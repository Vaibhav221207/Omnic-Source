"""Record-key alignment must stay faithful to the observed value contract."""
import unittest

from omnic.verify.compare import compare
from omnic.verify.contract import Rules


def text(value):
    return {"k": "str", "v": value}


def num(n):
    return {"k": "int", "v": str(n)}


def record(entries):
    return {"k": "map", "entries": entries}


class WideRecords(unittest.TestCase):
    def test_linear_number_of_key_inspections_on_wide_records(self):
        class Key(dict):
            inspections = 0

            def get(self, name, *default):
                if name == "k":
                    Key.inspections += 1
                return super().get(name, *default)

        size = 64
        left = record([[Key(text(str(i))), num(i)] for i in range(size)])
        right = record([[Key(text(str(i))), num(i)] for i in reversed(range(size))])
        self.assertTrue(compare(left, right, Rules(frozenset({"key_order_ignored"}))).equal)
        self.assertLessEqual(Key.inspections, 12 * size)

    def test_duplicate_observed_keys_pair_once(self):
        tail = [[text(f"spare{i}"), num(i)] for i in range(32)]
        left = record([[text("x"), num(1)], [text("x"), num(2)], *tail])
        right = record([[text("x"), num(1)], [text("x"), num(2)], *tail])
        out = compare(left, right, Rules())
        self.assertTrue(out.equal)

    def test_nfc_matches_cps_key_without_changing_difference_order_or_unknown(self):
        tail = [[text(f"spare{i}"), num(i)] for i in range(32)]
        # Same normalized text with different observed encodings.
        e1 = {"k": "str", "cps": [101, 769]}
        e2 = text("\u00e9")
        left = record([[text("other"), {"k": "opaque"}], [e2, num(1)], [e1, num(2)], *tail])
        right = record([[e1, num(1)], [text("other"), {"k": "null"}], [e2, num(2)], *tail])
        for cps in (True, False):
            if not cps:
                # Exercise the indexed path with the same decomposed key.
                e1.clear()
                e1.update(text("e\u0301"))
            out = compare(left, right, Rules(frozenset({"unicode_nfc_equal"})))
            self.assertEqual(out.unknown, ["result.other"])
            self.assertEqual([d.reason for d in out.differences], ["key order differs"])

    def test_mixed_key_fallback_and_missing_equals_null(self):
        tail = [[text(f"spare{i}"), num(i)] for i in range(32)]
        left = record([[num(1), {"k": "opaque"}], [text("leftonly"), {"k": "none"}], *tail])
        right = record([[num(1), num(0)], [text("rightonly"), {"k": "null"}], *tail])
        out = compare(left, right, Rules(frozenset({"missing_equals_null"})))
        self.assertEqual(out.unknown, ['result["1"]'])
        self.assertEqual(out.differences, [])
