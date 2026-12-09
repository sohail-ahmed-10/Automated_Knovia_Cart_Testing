"""Keep the number of lines sent under the chat app's rate limit."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable

WINDOW_S = 60.0


class Pacer:
    """At most `per_minute` sends in any rolling 60 s window.

    The chat app counts messages the same way (a rolling window), so the runner waits
    before a send that would be one too many. `per_minute <= 0` turns pacing off.
    """

    def __init__(
        self,
        per_minute: float,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        margin_s: float = 1.0,
    ) -> None:
        self.limit = int(per_minute)
        self.clock = clock
        self.sleep = sleep
        self.margin_s = margin_s
        self.sent: deque[float] = deque()

    def wait_time(self) -> float:
        """Seconds to wait before the next send is allowed (0 = send now)."""
        if self.limit <= 0:
            return 0.0
        self._forget_old(self.clock())
        if len(self.sent) < self.limit:
            return 0.0
        return max(0.0, self.sent[0] + WINDOW_S + self.margin_s - self.clock())

    def wait(self) -> float:
        """Sleep until a send is allowed; return the seconds waited."""
        delay = self.wait_time()
        if delay > 0:
            self.sleep(delay)
        return delay

    def slow_down(self, floor: int = 1) -> int | None:
        """After a rate-limit refusal: one line per minute fewer. Returns the new limit.

        Pacing that was turned off (0) stays off: that was a deliberate choice.
        """
        if self.limit <= 0:
            return None
        new = max(floor, self.limit - 1)
        if new == self.limit:
            return None
        self.limit = new
        return new

    def record_send(self) -> None:
        now = self.clock()
        self._forget_old(now)
        self.sent.append(now)

    def _forget_old(self, now: float) -> None:
        while self.sent and now - self.sent[0] >= WINDOW_S:
            self.sent.popleft()
