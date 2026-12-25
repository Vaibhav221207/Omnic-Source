"""`omnic verify`: the comparison operation (docs/VERIFY.md).

These tests start real Python and Node.js observers. Several pairs here are
ones a comparator that goes through JSON would get wrong (NaN vs null, -0,
undefined keys, big integers); each such test also shows that the JSON route
calls the two results equal, so the test can fail for the right reason.
"""

from __future__ import annotations

import contextlib
import functools
import io
import json
import re
import shutil
import tempfile
import textwrap
import unittest
from pathlib import Path

from tests.helpers import SRC  # noqa: F401  (puts src on the path)

from omnic import cli, verify_cli
from omnic.errors import EXIT_DIFFERENT, EXIT_INCOMPLETE, EXIT_OK, EXIT_USAGE
from omnic.verify import inputs as inputs_mod
from omnic.verify.compare import compare
from omnic.verify.contract import Contract, Rules
from omnic.errors import UsageError

CORE = SRC / "omnic" / "verify"


def floatt(value: float, ambiguous: bool = False) -> dict:
    import struct
    tree = {"k": "float", "bits": struct.pack(">d", value).hex(), "text": repr(value)}
    if ambiguous:
        tree["ambiguous"] = True
    return tree


def intt(value: int) -> dict:
    return {"k": "int", "v": str(value)}


def strt(value: str) -> dict:
    return {"k": "str", "v": value}


def mapt(*pairs) -> dict:
    return {"k": "map", "entries": [[strt(k), v] for k, v in pairs]}


class Pair:
    """Two small files in a temporary folder."""

    def __init__(self, test: unittest.TestCase, python: str, javascript: str,
                 inputs: list, suffix: str = ".mjs") -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="omnic-verify-test-"))
        test.addCleanup(shutil.rmtree, self.dir, True)
        self.left = self.dir / "left.py"
        self.right = self.dir / f"right{suffix}"
        self.left.write_text(textwrap.dedent(python), encoding="utf-8")
        self.right.write_text(textwrap.dedent(javascript), encoding="utf-8")
        self.inputs = self.dir / "inputs.jsonl"
        self.inputs.write_text("\n".join(json.dumps(i) for i in inputs) + "\n", encoding="utf-8")
        self.out = self.dir / "out"

    def run(self, *extra: str) -> tuple[int, str, dict]:
        code, text = run(["verify", str(self.left), str(self.right), "--inputs", str(self.inputs),
                          "--out", str(self.out), *extra])
        summary_file = self.out / "summary.json"
        summary = json.loads(summary_file.read_text(encoding="utf-8")) if summary_file.exists() else {}
        return code, text, summary

    def findings(self) -> list[dict]:
        return json.loads((self.out / "findings.json").read_text(encoding="utf-8"))["findings"]


def run(argv: list[str]) -> tuple[int, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(argv)
    return code, out.getvalue() + err.getvalue()


def json_route_equal(python_value, javascript_text: str) -> bool:
    """What a comparator that sends both results through JSON would conclude."""
    import subprocess
    js = subprocess.run(["node", "-e", f"process.stdout.write(JSON.stringify({javascript_text}))"],
                        capture_output=True, text=True, check=True).stdout
    return json.loads(json.dumps(python_value).replace("NaN", "null")) == json.loads(js)


@functools.cache
def supports_type_strip_api():
    """Check the actual Node on PATH, not the action runner runtime."""
    import subprocess
    result = subprocess.run(
        ["node", "-p", "typeof require('node:module').stripTypeScriptTypes === 'function'"],
        capture_output=True, text=True, timeout=30, check=True)
    return result.stdout.strip() == "true"


@functools.cache
def supports_native_typescript():
    """Test file loading independently of the expression-stripping API."""
    if not supports_type_strip_api():
        return False
    import subprocess
    fixture = verify_cli.SELFTEST / "pair.ts"
    result = subprocess.run(
        ["node", "--no-warnings", "-e",
         "import(require('node:url').pathToFileURL(process.argv[1]).href).catch(e=>{"
         "if(e.code==='ERR_UNKNOWN_FILE_EXTENSION') process.exitCode=3;"
         "else { console.error(e); process.exitCode=1; }})", str(fixture)],
        capture_output=True, text=True, timeout=30)
    if result.returncode == 3:
        return False
    result.check_returncode()
    return True


class RuntimeCapabilities(unittest.TestCase):
    def test_javascript_fixture_detects_all_known_differences_and_controls(self):
        fixtures = verify_cli.SELFTEST
        expected = json.loads((fixtures / "expected.json").read_text(encoding="utf-8"))
        given = inputs_mod.load(fixtures / "inputs.jsonl")
        from omnic.verify.run import Settings, verify
        from omnic.verify_api import side_for
        result = verify(side_for(fixtures / "pair.py"), side_for(fixtures / "pair.mjs"),
                        given, Contract.strict(), Settings(timeout=10))
        self.assertEqual({f["function"]["left"] for f in result.findings}, set(expected["different"]))
        self.assertEqual({f["function"] for f in result.summary["incomplete"]}, set(expected["incomplete"]))
        self.assertEqual(result.summary["inputs"]["same"], len(expected["same"]))

    def test_typescript_load_is_actionable_when_native_loading_unavailable(self):
        if supports_native_typescript():
            self.skipTest("Native TypeScript checks are covered separately on this Node runtime")
        for suffix in (".ts", ".mts", ".cts"):
            with self.subTest(suffix=suffix):
                pair = Pair(self, "def f(x): return x", "export const f = (x: number) => x;",
                            [{"args":[1]}], suffix=suffix)
                code, text, _ = pair.run()
                self.assertNotEqual(code, EXIT_OK)
                self.assertIn("TypeScript requires", text)
                self.assertIn("Node.js 24", text)
    def test_typescript_eval_is_independent_of_native_file_loading(self):
        # The strip API can exist even when native TypeScript file loading is disabled.
        import subprocess
        worker = SRC / "omnic" / "adapters" / "workers" / "verify_observer.mjs"
        process = subprocess.run(["node", "--no-warnings", str(worker)],
            input=json.dumps({"op":"eval","typescript":True,"code":"1 as number"})+"\n",
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(process.returncode, 0, process.stderr)
        marker = "\x1eOMNIC "
        self.assertTrue(process.stdout.startswith(marker), process.stdout)
        response = json.loads(process.stdout[len(marker):])
        if supports_type_strip_api():
            self.assertNotIn("failure", response)
            self.assertEqual(response["result"], floatt(1.0, ambiguous=True) | {"text": "1"})
        else:
            self.assertIn("TypeScript requires", response["failure"])
            self.assertIn("Node.js 24", response["failure"])
            self.assertNotIn("result", response)


class CoreIsLanguageNeutral(unittest.TestCase):
    def test_no_language_names_in_the_core(self):
        pattern = re.compile(r"python|javascript|typescript|\bnode\b|\.py\b|\.m?js\b|\.ts\b", re.I)
        for path in CORE.glob("*.py"):
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(pattern.search(line), f"{path.name}:{number}: {line.strip()}")

    def test_core_does_not_import_adapters(self):
        for path in CORE.glob("*.py"):
            self.assertNotIn("omnic.adapters", path.read_text(encoding="utf-8"), path.name)


class StrictComparison(unittest.TestCase):
    """The equality table in docs/VERIFY.md, on observed trees."""

    strict = Rules()

    def differs(self, a, b, rules=None):
        return bool(compare(a, b, rules or self.strict).differences)

    def test_whole_number_equals_ambiguous_number_only_when_exact(self):
        self.assertFalse(self.differs(intt(5), floatt(5.0, ambiguous=True)))
        self.assertTrue(self.differs(intt(2 ** 53 + 1), floatt(float(2 ** 53), ambiguous=True)))

    def test_integer_vs_float_of_a_language_that_keeps_them_apart(self):
        self.assertTrue(self.differs(intt(5), floatt(5.0)))
        self.assertFalse(self.differs(intt(5), floatt(5.0), Rules(frozenset({"int_float_equal"}))))

    def test_negative_zero(self):
        self.assertTrue(self.differs(floatt(0.0), floatt(-0.0)))
        self.assertTrue(self.differs(intt(0), floatt(-0.0, ambiguous=True)))
        self.assertFalse(self.differs(floatt(0.0), floatt(-0.0), Rules(frozenset({"negative_zero_equal"}))))

    def test_nan_equals_nan_but_not_null(self):
        self.assertFalse(self.differs(floatt(float("nan")), floatt(float("nan"))))
        self.assertTrue(self.differs(floatt(float("nan")), {"k": "null"}))

    def test_absent_values(self):
        self.assertFalse(self.differs({"k": "none"}, {"k": "null"}))
        self.assertTrue(self.differs({"k": "none"}, {"k": "undefined"}))
        self.assertFalse(self.differs({"k": "none"}, {"k": "undefined"},
                                      Rules(frozenset({"null_undefined_equal"}))))

    def test_missing_key_vs_key_holding_null(self):
        a, b = mapt(("x", intt(1))), mapt(("x", intt(1)), ("y", {"k": "null"}))
        self.assertTrue(self.differs(a, b))
        self.assertFalse(self.differs(a, b, Rules(frozenset({"missing_equals_null"}))))

    def test_key_order_and_key_kinds(self):
        a = mapt(("b", intt(1)), ("2", intt(2)))
        b = mapt(("2", intt(2)), ("b", intt(1)))
        self.assertTrue(self.differs(a, b))
        self.assertFalse(self.differs(a, b, Rules(frozenset({"key_order_ignored"}))))
        int_key = {"k": "map", "entries": [[intt(1), intt(1)]]}
        text_key = {"k": "map", "entries": [[strt("1"), intt(1)]]}
        self.assertTrue(self.differs(int_key, text_key, Rules(frozenset({"key_order_ignored"}))))

    def test_sequences_and_sets(self):
        t = {"k": "tuple", "items": [intt(1)]}
        lst = {"k": "list", "items": [intt(1)]}
        self.assertTrue(self.differs(t, lst))
        self.assertFalse(self.differs(t, lst, Rules(frozenset({"sequence_kinds_equal"}))))
        s1 = {"k": "set", "items": [intt(1), intt(2)]}
        s2 = {"k": "set", "items": [intt(2), intt(1)]}
        self.assertFalse(self.differs(s1, s2))
        self.assertTrue(self.differs({"k": "set", "items": [intt(1)]}, {"k": "set", "items": [intt(2)]}))

    def test_text_is_exact_unless_nfc_is_allowed(self):
        self.assertTrue(self.differs(strt("Café"), strt("Café")))
        self.assertFalse(self.differs(strt("Café"), strt("Café"),
                                      Rules(frozenset({"unicode_nfc_equal"}))))

    def test_errors(self):
        a = {"k": "error", "name": "KeyError", "message": "x"}
        b = {"k": "error", "name": "TypeError", "message": "y"}
        self.assertTrue(self.differs(a, b))
        self.assertTrue(self.differs(a, {"k": "undefined"}))
        mapped = Contract.from_data({"error_kinds": {"KeyError": "TypeError"}}).base
        self.assertFalse(self.differs(a, b, mapped))
        anything = Contract.from_data({"error_kinds": {"*": "*"}}).base
        self.assertFalse(self.differs(a, b, anything))
        self.assertTrue(self.differs(a, {"k": "null"}, anything), "an error never equals a value")

    def test_tolerance(self):
        rules = Contract.from_data({"float_tolerance": {"absolute": 1e-9}}).base
        self.assertTrue(self.differs(floatt(0.30000000000000004), floatt(0.3)))
        self.assertFalse(self.differs(floatt(0.30000000000000004), floatt(0.3), rules))

    def test_decimal(self):
        d = {"k": "decimal", "v": "1.10"}
        self.assertTrue(self.differs(d, floatt(1.1, ambiguous=True)))
        self.assertFalse(self.differs(d, floatt(1.1, ambiguous=True),
                                      Rules(frozenset({"decimal_number_equal"}))))

    def test_opaque_is_unknown_not_equal(self):
        result = compare({"k": "opaque", "type": "function"}, {"k": "opaque", "type": "function"}, self.strict)
        self.assertFalse(result.equal)
        self.assertEqual(result.unknown, ["result"])


class Contracts(unittest.TestCase):
    def test_unknown_rule_is_refused(self):
        with self.assertRaises(UsageError):
            Contract.from_data({"rules": ["close_enough"]})

    def test_real_difference_cannot_be_switched_on(self):
        with self.assertRaises(UsageError):
            Contract.from_data({"rules": ["real_difference"]})

    def test_per_function_rules_add_to_the_base(self):
        contract = Contract.from_data({"rules": ["key_order_ignored"],
                                       "functions": {"f": {"rules": ["negative_zero_equal"]}}})
        self.assertTrue(contract.for_function("f").on("key_order_ignored"))
        self.assertTrue(contract.for_function("f").on("negative_zero_equal"))
        self.assertFalse(contract.for_function("g").on("negative_zero_equal"))


class JsonBlindSpots(unittest.TestCase):
    """Differences a JSON round trip hides; omnic verify must report them."""

    PY = """
        def ratio(x):
            return {"value": float("nan")}

        def sign(x):
            return -0.0

        def person(name):
            return {"name": name}

        def big(n):
            return n * 3
    """
    JS = """
        export const ratio = (x) => ({ value: null });
        export const sign = (x) => 0;
        export const person = (name) => ({ name, nickname: undefined });
        export const big = (n) => n * 3;
    """

    def test_each_blind_spot_is_a_difference(self):
        self.assertTrue(json_route_equal({"value": float("nan")}, "{value: null}"))
        self.assertTrue(json_route_equal(-0.0, "0"))
        self.assertTrue(json_route_equal({"name": "a"}, "{name: 'a', nickname: undefined}"))
        pair = Pair(self, self.PY, self.JS, [
            {"function": "ratio", "args": [1]}, {"function": "sign", "args": [1]},
            {"function": "person", "args": ["a"]}, {"function": "big", "args": [3002399751580331]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_DIFFERENT, text)
        found = {f["function"]["left"]: f for f in pair.findings()}
        self.assertEqual(set(found), {"ratio", "sign", "person", "big"})
        self.assertEqual(found["big"]["left"]["result"], {"k": "int", "v": "9007199254740993"})


class NaturalPairs(unittest.TestCase):
    def test_same_behaviour_is_no_difference(self):
        pair = Pair(self, """
            import datetime
            def count(xs):
                return len(xs)
            def as_float(x):
                return float(x)
            def record(x):
                return {"value": x, "tags": ["a"], "none": None}
            def unique(xs):
                return set(xs)
            def day(x):
                return datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
            def fails(x):
                return None + x
            async def doubled(x):
                return x * 2
        """, """
            export const count = (xs) => xs.length;
            export const asFloat = (x) => x;
            export const record = (x) => ({ value: x, tags: ["a"], none: null });
            export const unique = (xs) => new Set(xs);
            export const day = (x) => new Date(Date.UTC(2024, 0, 1));
            export const fails = (x) => null.value + x;
            export const doubled = async (x) => x * 2;
        """, [{"function": f, "args": a} for f, a in [
            ("count", [[1, 2]]), ("as_float", [5]), ("record", [1.5]), ("unique", [[3, 1, 2]]),
            ("day", [0]), ("fails", [1]), ("doubled", [2])]])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_OK, text)
        self.assertEqual(summary["outcome"], "same")
        self.assertEqual(summary["inputs"]["run"], 7)


class Incomplete(unittest.TestCase):
    def test_value_that_cannot_be_compared(self):
        pair = Pair(self, "def make(x):\n    return lambda: x\n",
                    "export const make = (x) => () => x;\n", [{"args": [1]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_INCOMPLETE, text)
        self.assertIn("cannot be compared faithfully", summary["incomplete"][0]["reason"])

    def test_input_one_side_cannot_hold_is_skipped_not_rounded(self):
        pair = Pair(self, "def same(n):\n    return n\n", "export const same = (n) => n;\n",
                    [{"args": [9007199254740993]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_INCOMPLETE, text)
        self.assertEqual(summary["inputs"]["run"], 0)
        self.assertIn("cannot be represented", summary["incomplete"][0]["reason"])

    def test_one_sided_timeout_restarts_both_workers(self):
        pair = Pair(self, """
            count = 0
            def spin(x):
                global count
                count += 1
                return count
        """, """
            let count = 0;
            export function spin(x) {
                count++;
                while (x === 1) {}
                return count;
            }
        """, [{"args": [0]}, {"args": [1]}, {"args": [2]}])
        code, text, summary = pair.run("--timeout", "1")
        self.assertEqual(code, EXIT_INCOMPLETE, text)
        self.assertEqual(summary["inputs"]["same"], 2)
        self.assertEqual(pair.findings(), [])
        self.assertIn("no answer within", summary["incomplete"][0]["reason"])

    def test_call_that_runs_too_long_and_the_run_goes_on(self):
        pair = Pair(self, "def spin(x):\n    return x\n",
                    "export const spin = (x) => { while (x === 1) {} return x; };\n",
                    [{"args": [1]}, {"args": [2]}])
        code, text, summary = pair.run("--timeout", "1")
        self.assertEqual(code, EXIT_INCOMPLETE, text)
        self.assertEqual(summary["inputs"]["same"], 1, "the observer restarted and ran the next input")
        self.assertIn("no answer within", summary["incomplete"][0]["reason"])

    def test_difference_wins_over_incomplete(self):
        pair = Pair(self, "def f(x):\n    return x // 2\n", "export const f = (x) => x / 2;\n",
                    [{"args": [3]}, {"args": [9007199254740993]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_DIFFERENT, text)
        self.assertEqual(len(summary["incomplete"]), 1)


class InputsAndShrinking(unittest.TestCase):
    def test_input_changed_on_one_side_only(self):
        pair = Pair(self, "def ordered(xs):\n    return sorted(xs)\n",
                    "export const ordered = (xs) => xs.sort((a, b) => a - b);\n", [{"args": [[3, 1, 2]]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_DIFFERENT, text)
        [finding] = pair.findings()
        self.assertEqual(finding["differences"][0]["reason"], "the input is changed on one side only")

    def test_tuple_input_is_not_mistaken_for_a_change(self):
        pair = Pair(self, "def first(t):\n    return t[0]\n", "export const first = (t) => t[0];\n",
                    [{"args": [{"$v": "tuple", "items": [1, 2]}]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_OK, text)

    def test_shrinks_to_the_smallest_input(self):
        pair = Pair(self, "def total(xs):\n    return sum(x for x in xs if x > 0)\n",
                    "export const total = (xs) => xs.reduce((a, b) => a + b, 0);\n",
                    [{"args": [[5, 3, -2, 8, 1]]}])
        code, text, summary = pair.run("--max-shrink", "300")
        self.assertEqual(code, EXIT_DIFFERENT, text)
        [finding] = pair.findings()
        self.assertEqual(finding["input"], [[-1]])
        self.assertEqual(finding["original_input"], [[5, 3, -2, 8, 1]])
        self.assertTrue(finding["shrunk"])

    def test_shrinking_that_runs_out_of_tries_is_reported(self):
        pair = Pair(self, "def total(xs):\n    return sum(x for x in xs if x > 0)\n",
                    "export const total = (xs) => xs.reduce((a, b) => a + b, 0);\n",
                    [{"args": [[5, 3, -2, 8, 1]]}])
        code, text, summary = pair.run("--max-shrink", "1")
        self.assertEqual(code, EXIT_DIFFERENT, text)
        self.assertFalse(pair.findings()[0]["shrunk"])
        self.assertIn("shrinking stopped", summary["incomplete"][0]["reason"])

    def test_two_bugs_with_the_same_symptom_stay_two_findings(self):
        # Both bugs show as "different numbers" at result; shrinking the second
        # would land on the first one's input, and it must not be merged away.
        pair = Pair(self, "def total(xs):\n    return round(sum(xs))\n",
                    "export const total = (xs) => xs.length === 0 ? 1 : "
                    "Math.round(xs.reduce((a, b) => a + b, 0));\n",
                    [{"args": [[]]}, {"args": [[2.5]]}])
        code, text, summary = pair.run("--max-shrink", "300")
        self.assertEqual(code, EXIT_DIFFERENT, text)
        inputs = [f["input"] for f in pair.findings()]
        self.assertEqual(len(inputs), 2, inputs)
        self.assertIn([[]], inputs)

    def test_the_same_input_twice_is_one_finding(self):
        pair = Pair(self, "def half(n):\n    return n // 2\n",
                    "export const half = (n) => Math.trunc(n / 2);\n", [{"args": [-1]}, {"args": [-1]}])
        pair.run()
        self.assertEqual(len(pair.findings()), 1)

    def test_sys_exit_in_user_code_is_a_result(self):
        pair = Pair(self, "import sys\ndef check(n):\n    if n < 0:\n        sys.exit(3)\n    return n\n",
                    "export const check = (n) => n;\n", [{"args": [1]}, {"args": [-1]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_DIFFERENT, text)
        self.assertEqual(summary["inputs"]["same"], 1)
        [finding] = pair.findings()
        self.assertEqual(finding["left"]["result"]["name"], "SystemExit")

    def test_generation_is_repeatable_and_keeps_kinds(self):
        seeds = [inputs_mod.Input("f", [{"price": 10.5, "qty": 2, "name": "pen"}], "line 1")]
        first = inputs_mod.generate(seeds, 30, seed=7)
        again = inputs_mod.generate(seeds, 30, seed=7)
        self.assertEqual([i.args for i in first], [i.args for i in again])
        self.assertEqual(len(first), 30)
        for item in first:
            for key, value in item.args[0].items():
                self.assertNotEqual(value, None)
                if key == "qty":
                    self.assertIsInstance(value, int)
                if key == "name":
                    self.assertIsInstance(value, str)

    def test_big_integers_in_the_inputs_file_are_kept_exactly(self):
        pair = Pair(self, "def f(n):\n    return n % 10\n", "export const f = (n) => n % 10;\n",
                    [{"args": [1]}])
        pair.inputs.write_text('{"args": [123456789012345678901]}\n', encoding="utf-8")
        pair.run()
        summary = json.loads((pair.out / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["incomplete"][0]["input"],
                         [{"$v": "int", "digits": "123456789012345678901"}])


class CompareCases(unittest.TestCase):
    def test_order_repeated_inputs_and_mutation_without_extra_calls(self):
        from omnic.verify_api import compare_cases

        pair = Pair(self, """
            count = 0
            def add_one(items):
                global count
                count += 1
                items.append(count)
                return count
        """, """
            let count = 0;
            export function addOne(items) { return ++count; }
        """, [])
        original = [[]]
        cases = [{"id": name, "function": "add_one", "args": original} for name in ("b", "a")]
        rows = compare_cases(pair.left, pair.right, iter(cases))
        self.assertEqual([r["id"] for r in rows], ["b", "a"])
        self.assertEqual(original, [[]])
        self.assertEqual([r["left"]["value"] for r in rows], [1, 2])
        self.assertEqual([r["right"]["value"] for r in rows], [1, 2])
        self.assertEqual(rows[1]["left"]["after"], [[2]])
        self.assertEqual(rows[1]["right"]["after"], [[]])
        self.assertEqual(rows[1]["status"], "different")
        self.assertIn("argument 1", rows[1]["differences"][0]["path"])
        self.assertEqual(rows[0]["args"], [[]])
        self.assertFalse(pair.out.exists())

    def test_exact_errors_are_opt_in_and_keep_mutated_arguments(self):
        from omnic.verify_api import compare_cases

        pair = Pair(self, """
            def parse(items):
                items.append(3)
                raise ValueError("bad value")
        """, """
            export function parse(items) { items.push(3); throw new RangeError("Bad value"); }
        """, [])
        cases = [{"id": "invalid", "function": "parse", "args": [[]]}]
        contract = {"error_kinds": {"ValueError": "RangeError"}}
        [row] = compare_cases(pair.left, pair.right, cases, contract=contract)
        self.assertEqual(row["status"], "same")
        self.assertEqual(row["left"]["error"], {"type": "ValueError", "message": "bad value"})
        self.assertEqual(row["right"]["after"], [[3]])
        contract["functions"] = {"parse": {"rules": ["error_messages_exact"]}}
        [row] = compare_cases(pair.left, pair.right, cases, contract=contract)
        self.assertEqual(row["status"], "different")
        self.assertEqual(row["differences"][0]["path"], "result.message")

    def test_safe_numbers_text_and_special_values(self):
        from omnic.verify_api import compare_cases

        pair = Pair(self, """
            def values():
                return [2**55+1, float('nan'), float('inf'), None, {'$': '-0'}]
        """, """
            export function values() {
                return [2**55 + 1, -0, -Infinity, undefined, { '$': '-0' }];
            }
        """, [])
        [row] = compare_cases(pair.left, pair.right, [{"id": "special", "function": "values", "args": []}])
        self.assertEqual(row["status"], "different")
        a, b = row["left"]["value"], row["right"]["value"]
        self.assertEqual(a[0], {"$": "integer", "decimal": str(2**55+1)})
        self.assertEqual(b[0], {"$": "integer", "decimal": str(2**55)})
        self.assertEqual(a[1:4], [{"$": "NaN"}, {"$": "+Infinity"}, None])
        self.assertEqual(b[1:4], [{"$": "-0"}, {"$": "-Infinity"}, {"$": "undefined"}])
        self.assertNotEqual(a[4], b[1])
        json.dumps(row, allow_nan=False)

    def test_incomplete_is_distinct_and_next_case_still_runs(self):
        from omnic.verify_api import compare_cases

        typed = supports_native_typescript()
        pair = Pair(self, "def f(x):\n    return x\n",
                    "export const f = (x: number) => x;\n" if typed else "export const f = x => x;\n",
                    [], ".ts" if typed else ".mjs")
        cases = [{"id": str(n), "function": "f", "args": [n]} for n in (2**60+1, 2)]
        bad, good = compare_cases(pair.left, pair.right, cases)
        self.assertEqual(bad["status"], "incomplete")
        self.assertTrue(bad["incomplete"])
        self.assertIsNone(bad["right"])
        self.assertEqual(good["status"], "same")
        self.assertEqual(good["incomplete"], [])
        self.assertEqual(good["differences"], [])

    def test_unrepresentable_input_restarts_both_workers(self):
        from omnic.verify_api import compare_cases

        pair = Pair(self, """
            count = 0
            def tick(n):
                global count
                count += 1
                return count
        """, """
            let count = 0;
            export const tick = n => ++count;
        """, [])
        cases = [{"id": str(i), "function": "tick", "args": [n]}
                 for i, n in enumerate((1, 2, 2**53 + 1, 3, 4))]
        rows = compare_cases(pair.left, pair.right, cases)
        self.assertEqual([r["status"] for r in rows],
                         ["same", "same", "incomplete", "same", "same"])
        self.assertEqual([r["left"]["value"] for r in rows], [1, 2, 3, 1, 2])
        self.assertIsNone(rows[2]["right"])
        self.assertIn("cannot be represented", rows[2]["incomplete"][0])
        self.assertEqual([rows[i]["right"]["value"] for i in (0, 1, 3, 4)], [1, 2, 1, 2])

    def test_unobservable_result_keeps_both_workers_state(self):
        from omnic.verify_api import compare_cases

        pair = Pair(self, """
            count = 0
            def tick(opaque):
                global count
                count += 1
                return (lambda: count) if opaque else count
        """, """
            let count = 0;
            export function tick(opaque) {
                count++;
                return opaque ? () => count : count;
            }
        """, [])
        cases = [{"id": "opaque", "function": "tick", "args": [True]},
                 {"id": "next", "function": "tick", "args": [False]}]
        opaque, next_case = compare_cases(pair.left, pair.right, cases)
        self.assertEqual(opaque["status"], "incomplete")
        self.assertIsNotNone(opaque["left"])
        self.assertIsNotNone(opaque["right"])
        self.assertEqual(next_case["status"], "same")
        self.assertEqual(next_case["left"]["value"], 2)
        self.assertEqual(next_case["right"]["value"], 2)

    def test_snapshots_reused_arguments_and_keeps_tuple_identity(self):
        from omnic.verify_api import compare_cases

        pair = Pair(self, "def f(x):\n    return (x,)\n", "export const f = x => [x];\n", [])

        def cases():
            args = [{"n": 0}]
            for n in (1, 2):
                args[0]["n"] = n
                yield {"id": str(n), "function": "f", "args": args}

        first, second = compare_cases(pair.left, pair.right, cases(),
                                      contract={"rules": ["sequence_kinds_equal"]})
        self.assertEqual(first["args"], [{"n": 1}])
        self.assertEqual(first["status"], "same")
        self.assertEqual(first["left"]["value"], {"$": "tuple", "items": [{"n": 1}]})
        self.assertEqual(second["right"]["value"], [{"n": 2}])

    def test_reports_unknown_paths_even_when_another_value_differs(self):
        from omnic.verify_api import compare_cases

        pair = Pair(self, "def f():\n    return [1, lambda: 3]\n",
                    "export const f = () => [2, null];\n", [])
        [row] = compare_cases(pair.left, pair.right, [{"id": "partial", "function": "f", "args": []}])
        self.assertEqual(row["status"], "different")
        self.assertEqual(row["incomplete"], ["result[1]"])
        self.assertEqual(row["left"]["value"][1]["$"], "observed")

    def test_cli_and_replay_respect_the_message_rule(self):
        pair = Pair(self, "def f():\n    raise TypeError('small')\n",
                    "export function f() { throw new TypeError('large'); }\n", [{"args": []}])
        self.assertEqual(pair.run()[0], EXIT_OK)
        contract = pair.dir / "rules.json"
        contract.write_text('{"rules":["error_messages_exact"]}', encoding="utf-8")
        self.assertEqual(pair.run("--contract", str(contract))[0], EXIT_DIFFERENT)
        code, text = run(["verify", "--replay", str(pair.out / "findings.json"), "--finding", "F1"])
        self.assertEqual(code, EXIT_DIFFERENT, text)
        self.assertIn("result.message", text)

    def test_rejects_invalid_batch_before_calling_functions(self):
        from omnic.verify_api import compare_cases

        pair = Pair(self, """
            import pathlib
            def f(x):
                pathlib.Path(__file__).with_suffix('.called').touch()
                return x
        """, "export const f = x => x;\n", [])
        first = {"id": "one", "function": "f", "args": [0]}
        for extra in ({}, {"function": "absent"}, {"args": [float("nan")]},
                      {"args": [{1: "invalid"}]}, {"args": [("tuple",)]},
                      {"args": [{"$v": "typo"}]}, {"args": None}):
            second = {**first, "id": "two", **extra} if extra else first
            with self.subTest(extra=extra), self.assertRaises(UsageError):
                compare_cases(pair.left, pair.right, [first, second])
        self.assertFalse(pair.left.with_suffix(".called").exists())


class RecordsReplayReport(unittest.TestCase):
    def test_replay_follows_the_fix(self):
        pair = Pair(self, "def half(n):\n    return n // 2\n",
                    "export const half = (n) => Math.trunc(n / 2);\n", [{"args": [-3]}])
        code, text, _ = pair.run()
        self.assertEqual(code, EXIT_DIFFERENT, text)
        [finding] = pair.findings()
        self.assertIn("--replay", finding["replay"])
        findings_file = str(pair.out / "findings.json")
        code, text = run(["verify", "--replay", findings_file, "--finding", finding["id"]])
        self.assertEqual(code, EXIT_DIFFERENT, text)
        pair.right.write_text("export const half = (n) => Math.floor(n / 2);\n", encoding="utf-8")
        code, text = run(["verify", "--replay", findings_file, "--finding", finding["id"]])
        self.assertEqual(code, EXIT_OK, text)

    def test_replay_uses_the_copied_project_even_when_the_original_exists(self):
        pair = Pair(self, "def f(x):\n    return x\n",
                    "export const f = x => x + 1;\n", [{"args": [1]}])
        pair.out = pair.dir / "reports" / "my run"
        self.assertEqual(pair.run()[0], EXIT_DIFFERENT)
        with tempfile.TemporaryDirectory() as other:
            copy = shutil.copytree(pair.dir, Path(other) / "project copy")
            path = copy / pair.out.relative_to(pair.dir) / "findings.json"
            args = ["verify", "--replay", str(path), "--finding", pair.findings()[0]["id"]]
            self.assertEqual(run(args)[0], EXIT_DIFFERENT)
            (copy / pair.right.name).write_text("export const f = x => x;\n", encoding="utf-8")
            code, text = run(args)
            self.assertEqual(code, EXIT_OK, text)
            (copy / pair.right.name).unlink()
            self.assertEqual(run(args)[0], EXIT_USAGE)

    def test_replay_reads_original_absolute_path_records(self):
        pair = Pair(self, "def f(x):\n    return x\n",
                    "export const f = x => x + 1;\n", [{"args": [1]}])
        self.assertEqual(pair.run()[0], EXIT_DIFFERENT)
        path = pair.out / "findings.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        record["format"] = 1
        record["left"]["file"] = str(pair.left)
        record["right"]["file"] = str(pair.right)
        path.write_text(json.dumps(record), encoding="utf-8")
        code, text = run(["verify", "--replay", str(path), "--finding", record["findings"][0]["id"]])
        self.assertEqual(code, EXIT_DIFFERENT, text)

    def test_replay_rejects_an_unknown_format(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "findings.json"
            path.write_text('{"format": 99, "findings": [{"id": "F1"}]}', encoding="utf-8")
            code, text = run(["verify", "--replay", str(path), "--finding", "F1"])
            self.assertEqual(code, EXIT_USAGE)
            self.assertIn("unsupported findings format", text)

    def test_report_is_one_self_contained_page(self):
        pair = Pair(self, "def half(n):\n    return n // 2\n",
                    "export const half = (n) => Math.trunc(n / 2);\n", [{"args": [-3]}])
        pair.run()
        page = (pair.out / "report.html").read_text(encoding="utf-8")
        self.assertNotRegex(page, r"(src|href)=\"https?:")
        data = re.search(r'<script type="application/json" id="omnic-data">(.*?)</script>', page, re.S)
        view = json.loads(data.group(1))
        self.assertEqual(view["findings"][0]["input"], [-3])
        self.assertEqual(view["summary"]["outcome"], "different")

    def test_json_summary(self):
        pair = Pair(self, "def f(x):\n    return x\n", "export const f = (x) => x;\n", [{"args": [1]}])
        code, text, _ = pair.run("--json")
        self.assertEqual(code, EXIT_OK)
        self.assertEqual(json.loads(text)["outcome"], "same")


class TypeScript(unittest.TestCase):
    def test_typescript_file_runs_with_types_stripped(self):
        if not supports_native_typescript():
            self.skipTest("native TypeScript unavailable; unsupported-runtime behavior tested separately")
        pair = Pair(self, "def area(w, h):\n    return w * h\n",
                    "export function area(w: number, h: number): number { return w * h; }\n",
                    [{"args": [2, 3]}], suffix=".ts")
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_OK, text)
        self.assertEqual(summary["right"]["language"], "TypeScript")

    def test_typescript_enum_is_a_clear_error(self):
        if not supports_native_typescript():
            self.skipTest("native TypeScript unavailable; unsupported-runtime behavior tested separately")
        pair = Pair(self, "def f(x):\n    return x\n", "enum E { A }\nexport const f = (x: number) => x;\n",
                    [{"args": [1]}], suffix=".ts")
        code, text, _ = pair.run()
        self.assertNotEqual(code, EXIT_OK)
        self.assertIn("enum", text)


class Usage(unittest.TestCase):
    def test_mistakes_are_usage_errors(self):
        pair = Pair(self, "def f(x):\n    return x\n", "export const f = (x) => x;\n", [{"args": [1]}])
        code, _ = run(["verify", str(pair.left), str(pair.right)])
        self.assertEqual(code, EXIT_USAGE)
        code, _ = run(["verify", str(pair.left), str(pair.right), "--inputs", str(pair.inputs),
                       "--function", "nope", "--out", str(pair.out)])
        self.assertEqual(code, EXIT_USAGE)
        other = pair.dir / "x.rb"
        other.write_text("", encoding="utf-8")
        code, _ = run(["verify", str(pair.left), str(other), "--inputs", str(pair.inputs)])
        self.assertEqual(code, EXIT_USAGE)

    def test_names_match_across_naming_styles(self):
        pair = Pair(self, "def order_total(x):\n    return x\n", "export const orderTotal = (x) => x;\n",
                    [{"function": "order_total", "args": [1]}])
        code, text, summary = pair.run()
        self.assertEqual(code, EXIT_OK, text)
        self.assertEqual(summary["pairs"], [["order_total", "orderTotal"]])


class SelfTest(unittest.TestCase):
    def test_self_test_passes(self):
        code, text = run(["verify", "--self-test"])
        if supports_native_typescript():
            self.assertEqual(code, EXIT_OK, text)
        else:
            self.assertNotEqual(code, EXIT_OK)
            self.assertIn("TypeScript requires", text)
            self.assertIn("Node.js 24", text)

    def test_self_test_fails_when_a_known_difference_is_hidden(self):
        if not supports_native_typescript():
            self.skipTest("full JavaScript + TypeScript self-test requires native TypeScript")
        copy = Path(tempfile.mkdtemp(prefix="omnic-selftest-"))
        self.addCleanup(shutil.rmtree, copy, True)
        shutil.copytree(verify_cli.SELFTEST, copy, dirs_exist_ok=True)
        for name in ("pair.mjs", "pair.ts"):
            path = copy / name
            text = path.read_text(encoding="utf-8")
            path.write_text(re.sub(r"return \{ ratio: null \};", "return { ratio: NaN };", text),
                            encoding="utf-8")
        original = verify_cli.SELFTEST
        verify_cli.SELFTEST = copy
        try:
            code, text = run(["verify", "--self-test"])
        finally:
            verify_cli.SELFTEST = original
        self.assertNotEqual(code, EXIT_OK)
        self.assertIn("missed the known difference in nan_vs_null", text)


if __name__ == "__main__":
    unittest.main()
