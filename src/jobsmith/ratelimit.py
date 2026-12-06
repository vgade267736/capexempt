"""Shared request budgets per platform, safe across crawl threads.

Several employers are crawled at once, each with one request in flight, but
all Workday traffic leaves from one IP. Limits look per tenant (Salesforce
answered while Visa was blocked), yet many tenants' traffic from one IP may
still be judged together, so every Workday request draws from one token
bucket. The rate adapts: it creeps up after a run of successes and halves on
a real 429, and each wait carries jitter so parallel workers don't fire in
lockstep.
"""

from __future__ import annotations

import os
import random
import threading
import time


class Throttled(RuntimeError):
    """A tenant keeps answering 429: leave it for the next cycle."""


class Budget:
    def __init__(self, rate: float, floor: float, ceiling: float):
        self.rate, self.floor, self.ceiling = rate, floor, ceiling
        self._next = 0.0
        self._ok = 0
        self._lock = threading.Lock()

    def acquire(self) -> None:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            gap = 1.0 / self.rate
            # +-30% jitter on the spacing between requests.
            self._next = slot + gap * random.uniform(0.7, 1.3)
        wait = slot - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def success(self) -> None:
        with self._lock:
            self._ok += 1
            if self._ok >= 50:
                self._ok = 0
                self.rate = min(self.ceiling, self.rate * 1.1)

    def throttled(self) -> None:
        with self._lock:
            self._ok = 0
            self.rate = max(self.floor, self.rate / 2)


# JOBSMITH_WORKDAY_PACE > 1 slows the starting rate (pace 4 = a quarter).
_pace = float(os.environ.get("JOBSMITH_WORKDAY_PACE", "1") or 1)
WORKDAY = Budget(rate=3.0 / _pace, floor=0.5 / _pace, ceiling=6.0 / _pace)
