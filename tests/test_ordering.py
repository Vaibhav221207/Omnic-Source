"""Holding back a runtime's messages until the output they follow has arrived."""

import unittest

from tests.helpers import SRC  # noqa: F401  (puts the package on the path)

from omnic.ordering import OutputOrder


class Ordering(unittest.TestCase):
    def setUp(self):
        self.order = OutputOrder()
        self.passed = []

    def arrive(self, runtime, text, after=None, **how):
        return self.order.arrive(runtime, after or {}, lambda: self.passed.append(text), **how)

    def test_a_message_waits_for_the_output_it_follows(self):
        self.arrive("python", "p1", {"javascript": 2}, output=True)
        self.arrive("javascript", "j1", output=True)
        self.assertEqual(self.passed, ["j1"])
        self.arrive("javascript", "j2", output=True)
        self.assertEqual(self.passed, ["j1", "j2", "p1"])

    def test_one_runtime_keeps_its_order_behind_a_held_message(self):
        self.arrive("python", "p1", {"javascript": 1}, output=True)
        self.arrive("python", "result")
        self.assertEqual(self.passed, [])
        self.arrive("javascript", "j1", output=True)
        self.assertEqual(self.passed, ["j1", "p1", "result"])

    def test_waiting_goes_back_and_forth(self):
        self.arrive("python", "p1", {"javascript": 1}, output=True)
        self.arrive("python", "p2", {"javascript": 2}, output=True)
        self.arrive("javascript", "j1", output=True)
        self.arrive("javascript", "j2", {"python": 1}, output=True)
        self.assertEqual(self.passed, ["j1", "p1", "j2", "p2"])

    def test_nothing_waits_for_a_runtime_that_ended(self):
        self.arrive("python", "p1", {"javascript": 5}, output=True)
        self.arrive("javascript", "end", ended=True)
        self.assertEqual(self.passed, ["end", "p1"])

    def test_release_passes_on_everything_held(self):
        self.arrive("python", "p1", {"javascript": 5}, output=True)
        self.arrive("python", "fault")
        self.order.release("python")
        self.assertEqual(self.passed, ["p1", "fault"])

    def test_a_caller_may_deliver_only_when_nothing_is_due_before(self):
        # The caller then writes to a runtime itself, outside the lock.
        self.assertTrue(self.arrive("javascript", "call", may_wait=True))
        self.assertFalse(self.arrive("javascript", "early", {"python": 1}, may_wait=True))
        self.assertFalse(self.arrive("javascript", "behind", may_wait=True))
        self.assertEqual(self.passed, [])
        self.arrive("python", "p1", output=True)
        self.assertEqual(self.passed, ["p1", "early", "behind"])


if __name__ == "__main__":
    unittest.main()
