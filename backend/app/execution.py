"""Cooperative deadlines: no abandoned background work or implicit paid retries."""

import time
from collections.abc import Callable


class ExecutionTimeout(TimeoutError):
    pass


class Deadline:
    def __init__(self, seconds: float, parent: Callable[[], None] | None = None):
        self.until = time.monotonic() + max(0, seconds)
        self.parent = parent

    def check(self) -> None:
        if self.parent:
            self.parent()
        if time.monotonic() >= self.until:
            raise ExecutionTimeout("Execution deadline exceeded")


def check_if(check: Callable[[], None] | None) -> None:
    if check:
        check()
