"""Suppress repeat triage of the same firing alert inside a time window.

Alertmanager re-sends firing alerts every `repeat_interval`; paying for an LLM
call on each resend would be wasteful and noisy.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from threading import Lock


class TTLDeduper:
    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._seen: dict[str, float] = {}
        self._lock = Lock()

    def should_process(self, key: str) -> bool:
        """True the first time a key is seen in the window; records it as seen."""
        if self._ttl <= 0:
            return True
        now = self._clock()
        with self._lock:
            self._evict(now)
            if key in self._seen:
                return False
            self._seen[key] = now + self._ttl
            return True

    def forget(self, key: str) -> None:
        with self._lock:
            self._seen.pop(key, None)

    def __len__(self) -> int:
        with self._lock:
            self._evict(self._clock())
            return len(self._seen)

    def _evict(self, now: float) -> None:
        expired = [k for k, until in self._seen.items() if until <= now]
        for k in expired:
            del self._seen[k]
