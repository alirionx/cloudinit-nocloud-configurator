"""Limit of failed logins per username (NFR-019), counted per process (R-11)."""

import time
from collections.abc import Callable
from dataclasses import dataclass, field

MAX_FAILURES = 5
WINDOW_SECONDS = 5 * 60
LOCK_SECONDS = 5 * 60
# Bounds the memory used by attempts with many different (e.g. random) usernames.
MAX_ENTRIES = 10_000


@dataclass
class _Entry:
    failures: list[float] = field(default_factory=list)
    locked_until: float = 0.0


class LoginLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._entries: dict[str, _Entry] = {}

    def retry_after(self, username: str) -> int:
        """Seconds until `username` may try again; 0 if not locked."""
        entry = self._entries.get(username)
        if entry is None:
            return 0
        remaining = entry.locked_until - self._clock()
        return max(0, int(remaining + 0.999))

    def failed(self, username: str) -> None:
        now = self._clock()
        entry = self._entries.pop(username, None) or _Entry()
        entry.failures = [t for t in entry.failures if now - t < WINDOW_SECONDS] + [now]
        if len(entry.failures) >= MAX_FAILURES:
            entry.locked_until = now + LOCK_SECONDS
            entry.failures = []
        self._entries[username] = entry  # re-inserted: dict order = least recently failed
        self._prune(now)

    def succeeded(self, username: str) -> None:
        self._entries.pop(username, None)

    def _prune(self, now: float) -> None:
        if len(self._entries) <= MAX_ENTRIES:
            return
        for name, entry in list(self._entries.items()):
            stale = entry.locked_until <= now and all(
                now - t >= WINDOW_SECONDS for t in entry.failures
            )
            if stale:
                del self._entries[name]
        while len(self._entries) > MAX_ENTRIES:
            del self._entries[next(iter(self._entries))]
