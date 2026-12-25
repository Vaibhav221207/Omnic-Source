"""Keeping printed output in order when runtimes talk to each other directly.

Each runtime prints through its own pipe to Omnic. A call that goes through
Omnic keeps them in step, but a call that goes straight to the other runtime
does not: the callee's output could reach Omnic before what the caller printed
first. So every call and answer on a direct channel says how many output
messages its sender has produced, the receiver puts that number on its next
message to Omnic (`after`), and Omnic holds that message back until as many
have been passed on.
"""

from __future__ import annotations

import math
import threading
from collections import deque
from typing import Callable, Mapping


class OutputOrder:
    """Passes the runtimes' messages on in an order that respects `after`.

    Messages of one runtime are always passed on in the order they arrived.
    Several threads use this at once. The `deliver` functions run while its
    lock is held, so they must never wait: above all, never write to a runtime.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._passed: dict[str, float] = {}  # runtime -> its output messages passed on
        self._held: dict[str, deque] = {}  # runtime -> messages waiting, oldest first

    def arrive(
        self,
        runtime: str,
        after: Mapping[str, int],
        deliver: Callable[[], None],
        *,
        output: bool = False,
        ended: bool = False,
        may_wait: bool = False,
    ) -> bool:
        """A message arrived from `runtime`.

        `after` maps other runtimes to the number of their output messages that
        must be passed on first. `output` marks a message that is itself output;
        `ended` marks the last message a runtime will ever send, after which
        nothing waits for it.

        With `may_wait`, for a message the caller wants to deliver itself in a
        way that can block: True means it may do so now. Otherwise, and always
        when this returns False, `deliver` passes it on when it is due.
        """
        with self._lock:
            held = self._held.setdefault(runtime, deque())
            if may_wait and not held and self._due(after):
                return True
            held.append((after, deliver, output, ended))
            self._pass_on()
        return False

    def release(self, runtime: str) -> None:
        """Pass on all that is held for a runtime that is being closed, due or not."""
        with self._lock:
            held = self._held.get(runtime)
            while held:
                self._deliver(runtime, held.popleft())
            self._pass_on()

    def _due(self, after: Mapping[str, int]) -> bool:
        return all(self._passed.get(other, 0) >= count for other, count in after.items())

    def _deliver(self, runtime: str, message: tuple) -> None:
        _, deliver, output, ended = message
        if output:
            self._passed[runtime] = self._passed.get(runtime, 0) + 1
        if ended:
            self._passed[runtime] = math.inf
        deliver()

    def _pass_on(self) -> None:
        moved = True
        while moved:
            moved = False
            for runtime, held in self._held.items():
                while held and self._due(held[0][0]):
                    self._deliver(runtime, held.popleft())
                    moved = True
