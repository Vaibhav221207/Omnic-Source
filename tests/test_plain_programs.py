"""Ten ordinary mixed programs: no headers, no `shared[...]`, no glue.

Each one is written the way a newcomer would write it: Python lines and
JavaScript lines side by side, using each other's variables. This is the
"done" test for plain data crossing between languages (row 1 of the target).
Nine run; one does not yet and is kept in `KnownLimits` below, not hidden.
"""

import unittest

from tests.helpers import run_text

from omnic.errors import EXIT_OK

PROGRAMS = [
    ("order totals", """
        prices = [19.99, 5.49, 3.25]
        tax_rate = 0.18
        subtotal = sum(prices)
        print("subtotal", round(subtotal, 2))

        const total = subtotal * (1 + tax_rate);
        console.log("total", total.toFixed(2));
    """, "subtotal 28.73\ntotal 33.90\n"),

    ("word count", """
        const text = "the quick brown fox jumps over the lazy dog the end";
        const words = text.split(" ");

        from collections import Counter
        counts = Counter(words)
        print(counts.most_common(1))
    """, "[('the', 3)]\n"),

    ("temperature table", """
        celsius = [0, 37, 100]

        const fahrenheit = celsius.map(c => c * 9 / 5 + 32);

        print(fahrenheit)
    """, "[32, 98.6, 212]\n"),

    ("settings feed a loop", """
        retries = 3
        timeout = 30

        const attempts = Array.from({length: retries}, (_, i) => i + 1);
        console.log(attempts.join(","), timeout * 1000);
    """, "1,2,3 30000\n"),

    ("primes summed in javascript", """
        primes = [n for n in range(2, 30) if all(n % d for d in range(2, n))]

        const primeSum = primes.reduce((a, b) => a + b, 0);

        print(len(primes), primeSum)
    """, "10 129\n"),

    ("greeting built in javascript", """
        const name = "omnic";
        const greeting = `hello ${name}`;

        shout = greeting.upper()
        print(shout)
    """, "HELLO OMNIC\n"),

    ("grades", """
        scores = [88, 92, 79, 95]

        const average = scores.reduce((a, b) => a + b, 0) / scores.length;

        grade = "A" if average >= 90 else "B"
        print(round(average, 1), grade)
    """, "88.5 B\n"),

    ("filter records", """
        orders = [{"id": 1, "paid": True, "amount": 40}, {"id": 2, "paid": False, "amount": 15}, {"id": 3, "paid": True, "amount": 25}]

        const paid = orders.filter(o => o.paid);

        print(len(paid), sum(o["amount"] for o in paid))
    """, "2 65\n"),

    ("inventory edited by both", """
        inventory = {"apples": 3, "pears": 0}

        inventory.pears = 7;
        inventory["plums"] = 2;

        for name in sorted(inventory):
            print(name, inventory[name])
    """, "apples 3\npears 7\nplums 2\n"),
]


BALANCE = ("running balance", """
    balance = 100
    print("start", balance)

    balance += 50;
    balance -= 20;
    console.log("js balance", balance);

    print("end", balance)
""", "start 100\njs balance 130\nend 130\n")


class KnownLimits(unittest.TestCase):
    """An ordinary program that does not run yet, kept visible on purpose.

    A line such as `balance += 50;` is valid Python and valid JavaScript, and
    means the same only for some values (numbers, with whole numbers only up
    to 2**53), so Omnic cannot place it from the line alone and asks for a tag.
    Placing it needs the value of the variable at that point, which Omnic does
    not track. When the program starts to pass, this test reports an
    unexpected success: move it into PROGRAMS.
    """

    @unittest.expectedFailure
    def test_running_balance(self):
        _, program, expected = BALANCE
        run = run_text(program)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, expected))


class PlainPrograms(unittest.TestCase):
    def test_every_program_runs_with_no_glue(self):
        for title, program, expected in PROGRAMS:
            with self.subTest(title):
                run = run_text(program)
                self.assertEqual(run.exit_code, EXIT_OK, (run.failures, run.not_runnable_plan and
                                                         [p.message for p in run.not_runnable_plan.errors]))
                self.assertEqual(run.stdout, expected)

    def test_none_of_them_uses_shared_or_a_header(self):
        for title, program, _ in PROGRAMS:
            with self.subTest(title):
                self.assertNotIn("shared", program)
                self.assertNotIn("[python]", program)
                self.assertNotIn("[javascript]", program)


class TemplateStrings(unittest.TestCase):
    """Names used only inside `${...}` are read too (found by Codex, 15 Dec 2026)."""

    def test_a_python_value_used_only_in_a_template_crosses(self):
        run = run_text("""
            count = len([1, 2])
            label = "items"
            console.log(`${count} ${label.toUpperCase()}, nested ${`${count * 2}`}`);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "2 ITEMS, nested 4\n"), run.failures)

    def test_a_template_inside_a_function_still_reads_its_own_parameter(self):
        run = run_text("""
            prefix = "#"
            function tag(n) { return `${prefix}${n}`; }
            console.log(tag(7));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "#7\n"), run.failures)


class InnerNames(unittest.TestCase):
    """A JavaScript name inside a function or block is not a top-level variable,
    even when Python has a top-level name spelled the same (found 15 Dec 2026:
    a request handler's `date` broke every call to Python)."""

    def test_a_local_const_does_not_drag_in_a_python_import(self):
        run = run_text("""
            from datetime import date
            def check(text):
                return date.fromisoformat(text).year

            async function handle(entry) {
              const date = entry.date.trim();
              return await python.check(date);
            }
            handle({date: " 2026-11-03 "}).then(console.log);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "2026\n"), run.failures)

    def test_destructured_names_and_parameters_stay_local(self):
        run = run_text("""
            from datetime import date
            import re
            def size(text):
                return len(text)

            const measure = async ({date}, re) => await python.size(date + re);
            measure({date: "abc"}, "de").then(console.log);
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "5\n"), run.failures)

    def test_catch_and_loop_names_stay_local(self):
        run = run_text("""
            import json as error
            item = {"kept": True}
            def ok():
                return "fine"

            async function go() {
              try { throw new Error("x"); } catch (error) { console.log(error.message); }
              for (const item of [1, 2]) console.log(item);
              console.log(await python.ok());
            }
            go();
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "x\n1\n2\nfine\n"), run.failures)

    def test_a_top_level_name_used_inside_a_function_still_crosses(self):
        run = run_text("""
            rate = 3
            function scale(n) { const local = n * rate; return local; }
            console.log(scale(2));
        """)
        self.assertEqual((run.exit_code, run.stdout), (EXIT_OK, "6\n"), run.failures)


if __name__ == "__main__":
    unittest.main()
