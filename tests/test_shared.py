"""Which values may cross between runtimes."""

import math
import unittest

from tests import helpers  # noqa: F401  (sets up the import path)

from omnic.errors import SharedValueError
from omnic.shared import MAX_DEPTH, MAX_SAFE_INTEGER, encode_store, validate_store


class ValidateStore(unittest.TestCase):
    def test_supported_values_survive(self):
        store = {
            "text": "héllo ☃", "yes": True, "nothing": None, "whole": 42, "part": 1.5,
            "list": [1, "two", [3, {"four": 4}]], "record": {"nested": {"deep": [None]}},
        }
        self.assertEqual(validate_store(store), store)

    def test_result_is_a_copy(self):
        inner = [1, 2]
        result = validate_store({"items": inner})
        inner.append(3)
        self.assertEqual(result, {"items": [1, 2]})

    def test_tuple_becomes_list(self):
        self.assertEqual(validate_store({"point": (1, 2)}), {"point": [1, 2]})

    def test_safe_integer_limits(self):
        validate_store({"n": MAX_SAFE_INTEGER, "m": -MAX_SAFE_INTEGER})
        for bad in (MAX_SAFE_INTEGER + 1, -MAX_SAFE_INTEGER - 1, float(2**60)):
            with self.assertRaises(SharedValueError) as caught:
                validate_store({"big": bad})
            self.assertIn('shared["big"]', str(caught.exception))

    def test_non_finite_numbers_rejected(self):
        for bad in (math.nan, math.inf, -math.inf):
            with self.assertRaises(SharedValueError):
                validate_store({"x": bad})

    def test_unsupported_types_name_the_entry(self):
        cases = {"set": {1}, "bytes": b"x", "function": len, "object": object()}
        for name, value in cases.items():
            with self.assertRaises(SharedValueError) as caught:
                validate_store({"outer": [0, {name: value}]})
            self.assertIn(f'shared["outer"][1]["{name}"]', str(caught.exception))

    def test_non_text_keys_rejected(self):
        with self.assertRaises(SharedValueError) as caught:
            validate_store({"table": {1: "one"}})
        self.assertIn("keys must be text", str(caught.exception))

    def test_circular_data_rejected(self):
        loop = []
        loop.append(loop)
        with self.assertRaises(SharedValueError) as caught:
            validate_store({"loop": loop})
        self.assertIn("circular", str(caught.exception))

    def test_same_list_twice_is_not_circular(self):
        twice = [1]
        self.assertEqual(validate_store({"a": twice, "b": twice}), {"a": [1], "b": [1]})

    def test_depth_limit(self):
        value = current = []
        for _ in range(MAX_DEPTH + 2):
            deeper = []
            current.append(deeper)
            current = deeper
        with self.assertRaises(SharedValueError) as caught:
            validate_store({"deep": value})
        self.assertIn("nested more than", str(caught.exception))

    def test_store_must_be_a_dictionary(self):
        with self.assertRaises(SharedValueError):
            validate_store([1, 2])

    def test_lone_surrogate_rejected(self):
        with self.assertRaises(SharedValueError):
            validate_store({"text": "\ud800"})

    def test_bool_is_not_treated_as_a_number(self):
        self.assertIs(validate_store({"flag": True})["flag"], True)

    def test_encode_is_ascii_json(self):
        self.assertEqual(encode_store({"a": "é"}), '{"a":"\\u00e9"}')


if __name__ == "__main__":
    unittest.main()
