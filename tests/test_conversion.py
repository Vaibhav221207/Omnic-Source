"""What happens to a value's type and identity when it crosses languages.

The aim: a value is not changed silently. It arrives as it was, or the program
stops at the line that needs it and says why. The known exceptions are listed
in the user guide.
"""

import sys
import unittest
from unittest import mock

from tests.helpers import run_text

from omnic.adapters.base import Links
from omnic.engine import _Hub
from omnic.errors import EXIT_BLOCK_FAILED, EXIT_OK
from omnic.names import Names


class Case(unittest.TestCase):
    def prints(self, source, expected):
        run = run_text(source)
        self.assertEqual(run.exit_code, EXIT_OK, run.failures)
        self.assertEqual(run.stdout, expected)

    def refused(self, source, *words):
        run = run_text(source)
        self.assertNotEqual(run.exit_code, EXIT_OK, run.stdout)
        message = run.error.message
        for word in words:
            self.assertIn(word, message)


class Numbers(Case):
    def test_a_float_stays_a_float_after_javascript_changes_it(self):
        self.prints("""
            [python]
            price = 3.0

            [javascript]
            price = price + 1;

            [python]
            print(repr(price))
        """, "4.0\n")

    def test_items_javascript_did_not_touch_keep_their_type(self):
        self.prints("""
            [python]
            items = [1.0, 2]

            [javascript]
            items.push(4);

            [python]
            print(items)
        """, "[1.0, 2, 4]\n")

    def test_a_list_of_floats_stays_a_list_of_floats(self):
        self.prints("""
            [python]
            prices = [1.0, 2.5]

            [javascript]
            prices.push(3);
            prices[1] = 2;

            [python]
            print(prices)
        """, "[1.0, 2.0, 3.0]\n")

    def test_whole_and_fractional_numbers_keep_working(self):
        self.prints("""
            [python]
            count = 1
            ratio = 1

            [javascript]
            count += 1;
            ratio = ratio / 2;

            [python]
            print(count, ratio)
        """, "2 0.5\n")

    def test_shared_data_javascript_did_not_touch_is_unchanged(self):
        self.prints("""
            [python]
            shared["x"] = 5.0
            shared["pair"] = (1, 2)
            shared["rows"] = [{"price": 3.0}]

            [javascript]
            shared.other = 1;

            [python]
            print(shared["x"], shared["pair"], shared["rows"])
        """, "5.0 (1, 2) [{'price': 3.0}]\n")

    def test_dictionary_key_order_is_kept(self):
        self.prints("""
            [python]
            codes = {"b": 1, "10": 2}

            [javascript]
            codes.b = 5;

            [python]
            print(list(codes))
        """, "['b', '10']\n")


class Aliases(Case):
    def test_a_second_python_name_sees_a_change_made_in_javascript(self):
        self.prints("""
            [python]
            items = [1, 2]
            backup = items

            [javascript]
            items.push(3);

            [python]
            print(backup, backup is items)
        """, "[1, 2, 3] True\n")

    def test_javascript_replacing_a_list_leaves_the_other_python_name_alone(self):
        self.prints("""
            [python]
            items = [1, 2]
            backup = items

            [javascript]
            items = items.concat([3]);

            [python]
            print(items, backup)
        """, "[1, 2, 3] [1, 2]\n")

    def test_replacing_a_list_with_an_equal_one_also_separates_the_names(self):
        self.prints("""
            [python]
            items = [1, 2]
            backup = items

            [javascript]
            items = items.slice();

            [javascript]
            items.push(3);

            [python]
            print(items, backup)
        """, "[1, 2, 3] [1, 2]\n")

    def test_a_second_javascript_name_sees_a_change_made_in_python(self):
        self.prints("""
            [javascript]
            let items = [1, 2];
            let backup = items;

            [python]
            items.append(3)

            [javascript]
            console.log(JSON.stringify(backup));
        """, "[1,2,3]\n")

    def test_a_const_list_can_be_changed_in_place_from_python(self):
        self.prints("""
            [javascript]
            const items = [1, 2];

            [python]
            items.append(3)

            [javascript]
            console.log(JSON.stringify(items));
        """, "[1,2,3]\n")

    def test_the_second_name_sees_the_change_even_if_the_first_is_never_read_again(self):
        self.prints("""
            [python]
            items = [1, 2]
            backup = items

            [javascript]
            items.push(3);

            [python]
            print(backup)
        """, "[1, 2, 3]\n")

    def test_two_names_for_one_list_stay_one_list_in_the_other_language(self):
        self.prints("""
            [python]
            items = [1, 2]
            backup = items

            [javascript]
            items.push(3);
            console.log(backup.length, backup === items);

            [python]
            print(backup, backup is items)
        """, "3 true\n[1, 2, 3] True\n")


class Missing(Case):
    def test_undefined_is_never_replaced_by_the_old_value(self):
        self.refused("""
            [javascript]
            let x = 1;

            [python]
            print(x)

            [javascript]
            x = undefined;

            [python]
            print(x)
        """, "`x`", "undefined")

    def test_a_deleted_python_variable_is_not_left_behind_in_javascript(self):
        self.refused("""
            [python]
            x = 1

            [javascript]
            console.log(x);

            [python]
            del x

            [javascript]
            console.log(x);
        """, "`x`", "deleted")

    def test_a_new_value_after_undefined_crosses_normally(self):
        self.prints("""
            [javascript]
            let x = 1;

            [python]
            print(x)

            [javascript]
            x = undefined;

            [javascript]
            x = 2;

            [python]
            print(x)
        """, "1\n2\n")


class DuringACall(Case):
    """A call carries changed plain variables in both directions."""

    def test_a_change_made_by_a_call_is_not_overwritten(self):
        self.prints("""
            [python]
            state = {"hits": 0}
            def bump():
                state["hits"] += 1

            [javascript]
            await python.bump();
            state.name = "x";

            [python]
            print(state["hits"])
        """, "1\n")

    def test_a_call_reads_the_callers_newest_value(self):
        self.prints("""
            [python]
            label = "old"
            def show():
                return label

            [javascript]
            label = "new";
            console.log(await python.show());
        """, "new\n")

    def test_the_caller_sees_a_change_made_by_the_call(self):
        self.prints("""
            [python]
            count = 0
            def bump():
                global count
                count += 1

            [javascript]
            for (let i = 0; i < 3; i++) { await python.bump(); }
            console.log(count);
        """, "3\n")

    def test_a_later_change_by_the_caller_keeps_the_calls_change(self):
        self.prints("""
            [python]
            total = 0
            def add(n):
                global total
                total += n

            [javascript]
            total = 10;
            await python.add(5);
            total = total + 1;

            [python]
            print(total)
        """, "16\n")

    def test_a_calls_change_reaches_the_next_block(self):
        # A worker can print its own copy even when Omnic has a stale one.
        records = []

        def remember(plan, registry):
            records.append(Names(plan, registry))
            return records[-1]

        with mock.patch("omnic.engine.Names", side_effect=remember):
            self.prints("""
                [python]
                count = 0
                def bump():
                    global count
                    count += 1

                [javascript]
                await python.bump();

                [javascript]
                console.log(count);
            """, "1\n")
        entry = records[0]._table["count"]
        self.assertEqual(entry.value, 1)
        for language in ("python", "javascript"):
            self.assertEqual(records[0]._held[language]["count"], entry.version)

    def test_nested_call_carries_each_change_and_keeps_the_same_list(self):
        self.prints("""
            [python]
            steps = []
            backup = steps
            def inner():
                steps.append("inner")

            [javascript]
            async function outer() {
              steps.push("before");
              await python.inner();
              steps.push("after");
            }

            [python]
            steps.append("start")
            javascript.outer()
            print(backup, backup is steps)
        """, "['start', 'before', 'inner', 'after'] True\n")

    def test_a_previous_block_report_is_not_delivery_to_the_other_worker(self):
        self.prints("""
            [python]
            label = "old"
            def read_label():
                return label

            [javascript]
            label = "new";

            [javascript]
            console.log(await python.read_label());
        """, "new\n")

    def test_a_callback_after_the_last_block_uses_the_same_rules(self):
        with mock.patch.object(_Hub, "_call", autospec=True, side_effect=_Hub._call) as relay:
            self.prints("""
                [python]
                total = 0
                def add():
                    global total
                    total += 5

                [javascript]
                setTimeout(async () => {
                  total = 10;
                  await python.add();
                  console.log(total);
                }, 500);
            """, "15\n")
        if sys.platform == "win32":
            self.assertEqual(relay.call_count, 1 if self.relay_only else 0)

    relay_only = False

    def test_a_write_without_a_read_still_precedes_the_call(self):
        # Python does not need to import the old value to replace it.
        self.prints("""
            [javascript]
            let label = "old";
            function readLabel() { return label; }

            [python]
            label = "new"
            print(javascript.readLabel())
        """, "new\n")

    def test_catching_an_exception_keeps_changes_before_the_raise(self):
        self.prints("""
            [python]
            count = 0
            def bump():
                global count
                count += 1
                raise ValueError("stop")

            [javascript]
            try { await python.bump(); } catch (error) { console.log(count); }
        """, "1\n")

    def test_a_pending_reply_competes_with_a_local_write(self):
        # Both writes start from 0. The JS write wins this tie, including
        # when the Python reply arrives before the next outgoing call.
        self.prints("""
            [python]
            count = 0
            def bump():
                global count
                count += 1
            def read_count():
                return count

            [javascript]
            const pending = python.bump();
            count = 20;
            await pending;
            console.log(count, await python.read_count());
        """, "20 20\n")

    def test_rebinding_an_alias_keeps_the_object_that_was_mutated(self):
        self.prints("""
            [python]
            items = [1]
            backup = items
            alias = []
            def append_item():
                items.append(3)
                print(alias is items, backup is items, backup)

            [javascript]
            alias = items;
            items.push(2);
            await python.append_item();
        """, "True True [1, 2, 3]\n")

    def test_a_bad_return_value_does_not_hide_a_successful_write(self):
        self.prints("""
            [javascript]
            let count = 0;
            function bump() { count++; return new Map(); }

            [python]
            try:
                javascript.bump()
            except Exception:
                print(count)
        """, "1\n")

    def test_a_first_undefined_value_stops_the_call_before_the_function_runs(self):
        run = run_text("""
            [python]
            def read_label():
                print("called")
                return label
            [javascript]
            let label = undefined;
            await python.read_label();
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED, run.failures)
        self.assertEqual(run.stdout, "")
        self.assertEqual(run.error.line, 7)
        self.assertIn("label", run.error.message)

    def test_writing_the_previous_local_value_is_still_a_change(self):
        self.prints("""
            [python]
            label = "first"

            [javascript]
            label = "second";
            function readLabel() { return label; }

            [python]
            label = "first"
            print(javascript.readLabel())
        """, "first\n")

    def test_a_python_parameter_is_not_a_shared_global(self):
        # An unrelated JS value must neither cross nor cost a copy per call.
        self.prints("""
            [javascript]
            const item = new Map();

            [python]
            def describe(item):
                return item.upper()

            [javascript]
            console.log(await python.describe("ok"));
        """, "OK\n")

    def test_bad_value_stops_the_call_at_the_callers_line(self):
        run = run_text("""
            [python]
            label = "old"
            def read_label():
                print("called")
                return label
            [javascript]
            label = new Map();
            await python.read_label();
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED, run.failures)
        self.assertEqual(run.stdout, "")
        self.assertEqual(run.error.line, 8)
        self.assertIn("label", run.error.message)
        self.assertIn("Map", run.error.message)

    def test_bad_value_in_the_answer_fails_at_the_callers_line(self):
        run = run_text("""
            [javascript]
            let label = "ok";
            function change() { label = new Map(); }
            [python]
            print(label)
            javascript.change()
        """)
        self.assertEqual(run.exit_code, EXIT_BLOCK_FAILED, run.failures)
        self.assertEqual(run.error.line, 6)
        self.assertIn("label", run.error.message)

    def test_javascript_server_sees_the_final_count_under_load(self):
        # One writer with a lock. The requests overlap and answers can arrive
        # out of order. Read the final value from JavaScript, without a call.
        self.prints("""
            [python]
            import threading
            lock = threading.Lock()
            count = 0
            def bump():
                global count
                with lock:
                    count += 1
                    return count

            [javascript]
            const http = require("http");
            const server = http.createServer(async (req, res) => {
              res.end(String(await python.bump()));
            });
            server.listen(0, "127.0.0.1", async () => {
              const url = "http://127.0.0.1:" + server.address().port;
              const get = () => new Promise((resolve, reject) => {
                http.get(url, res => {
                  let body = "";
                  res.on("data", chunk => body += chunk);
                  res.on("end", () => resolve(Number(body)));
                }).on("error", reject);
              });
              const answers = [];
              for (let batch = 0; batch < 10; batch++) {
                answers.push(...await Promise.all(Array.from({length: 20}, get)));
              }
              server.close();
              console.log(answers.sort((a,b) => a-b).every((n,i) => n === i+1), count);
            });
        """, "true 200\n")


class DuringACallThroughOmnic(DuringACall):
    relay_only = True

    def setUp(self):
        patch = mock.patch.object(Links, "for_this_run", return_value=None)
        patch.start()
        self.addCleanup(patch.stop)


class AlreadyRefused(Case):
    """Types with no exact partner stop the program instead of changing."""

    def test_python_types_javascript_cannot_hold_exactly(self):
        for value in ('float("nan")', "2**60", 'b"hi"', "{1, 2}"):
            with self.subTest(value=value):
                self.refused(f"""
                    [python]
                    odd = {value}

                    [javascript]
                    console.log(odd);
                """, "`odd`")

    def test_javascript_types_python_cannot_hold_exactly(self):
        for value in ("NaN", "5n", "new Date(0)", "new Map()", "new Uint8Array(1)", "{a: undefined}"):
            with self.subTest(value=value):
                self.refused(f"""
                    [javascript]
                    let odd = {value};

                    [python]
                    print(odd)
                """, "`odd`")


if __name__ == "__main__":
    unittest.main()
