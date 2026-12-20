"""Reclaim old cycles during a quiet World interval, before the next login."""

import gc
import threading
import time


class IdleCollection:
    """Single-consumer maintenance for the existing performance monitor."""

    QUIET_SECONDS = 60
    COOLDOWN_SECONDS = 300

    def __init__(self, connections, *, clock=time.monotonic):
        self.connections = connections
        self.clock = clock
        self.last_full = gc.get_stats()[2]["collections"]
        self.next_allowed = 0.0
        self.handled = None

    def poll(self, profiler, stopping):
        now = self.clock()
        full = gc.get_stats()[2]["collections"]
        if full != self.last_full:
            # An automatic collection already handled older cycles.
            self.last_full = full
            self.next_allowed = now + self.COOLDOWN_SECONDS
        idle_since = self.connections.idle_since()
        if (
            idle_since is None
            or idle_since == self.handled
            or now < idle_since + self.QUIET_SECONDS
            or now < self.next_allowed
            or not gc.isenabled()
        ):
            return
        # CPython 3.12 counts gen-1 collections since the last full pass.
        # A full pass may remain pending until enough old objects accumulate.
        threshold = gc.get_threshold()[2]
        if threshold <= 0 or gc.get_count()[2] < threshold:
            return
        # TLS setup and logout checkpoints can outlive registry membership.
        # Recheck the empty interval and release all locks before collecting.
        if (
            any(t.name == "wakfu-client-session" for t in threading.enumerate())
            or self.connections.idle_since() != idle_since
            or stopping.is_set()
        ):
            return
        self.handled = idle_since
        with profiler.span("maintenance.idle_gc"):
            gc.collect(2)
        self.last_full = gc.get_stats()[2]["collections"]
        self.next_allowed = self.clock() + self.COOLDOWN_SECONDS
