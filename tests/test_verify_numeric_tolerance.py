"""Regression checks for lossless numerical tolerance."""
import json
import unittest
from tests.test_verify import Pair, floatt, intt
from omnic.errors import EXIT_DIFFERENT, EXIT_OK, UsageError
from omnic.verify.compare import compare
from omnic.verify.contract import Contract, Rules

def tol(a=0,r=0):
    return Contract.from_data({"float_tolerance":{"absolute":a,"relative":r}}).base

class NumericTolerance(unittest.TestCase):
    def test_zero_tolerance_does_not_round_an_exact_integer(self):
        a,b=intt(2**53+1),floatt(float(2**53),True)
        for left,right in ((a,b),(b,a)):
            self.assertFalse(compare(left,right,tol()).equal)
            self.assertTrue(compare(left,right,tol(1)).equal)

    def test_huge_integer_does_not_raise(self):
        self.assertFalse(compare(intt(10**400),floatt(1.0,True),tol(.1,.1)).equal)
        self.assertTrue(compare(intt(10**400),floatt(1.0,True),tol(0,1)).equal)

    def test_opposite_finite_extremes(self):
        self.assertFalse(compare(floatt(1e308),floatt(-1e308),tol(0,1.8)).equal)
        self.assertTrue(compare(floatt(1e308),floatt(-1e308),tol(0,2)).equal)

    def test_very_large_integer_remains_observable(self):
        a={"k":"int","v":"1"+"0"*5000}
        self.assertFalse(compare(a,floatt(1.0),Rules()).equal)
        self.assertFalse(compare(a,floatt(1.0),tol(.1,.1)).equal)

    def test_invalid_huge_tolerance_is_usage_error(self):
        with self.assertRaises(UsageError):
            tol(10**400)

    def test_real_workers_and_report(self):
        pair=Pair(self, """
            def loss(): return 2**53+1
            def huge(): return 10**400
            def extremes(): return 1e308
            def close(): return 5
            ""","""
            export const loss = () => 2**53;
            export const huge = () => 1;
            export const extremes = () => -1e308;
            export const close = () => 5.05;
            """,[{"function":f,"args":[]} for f in ("loss","huge","extremes","close")])
        rule=pair.dir/"contract.json"
        rule.write_text(json.dumps({"float_tolerance":{"absolute":0,"relative":0},"functions":{
            "huge":{"float_tolerance":{"absolute":.1,"relative":.1}},
            "extremes":{"float_tolerance":{"absolute":0,"relative":1.8}},
            "close":{"float_tolerance":{"absolute":.1,"relative":0}}}}),encoding="utf-8")
        code, text, summary=pair.run("--contract",str(rule))
        self.assertEqual(code,EXIT_DIFFERENT,text)
        self.assertEqual({f["function"]["left"] for f in pair.findings()},{"loss","huge","extremes"})
        self.assertFalse(summary["incomplete"])
