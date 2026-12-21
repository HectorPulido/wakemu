"""Bound automatic old-generation collection deferral during native AI turns."""
import gc
import sys
from threading import RLock


_SUPPORTED = sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 12)
_DEFAULT = (700, 10, 10)
# CPython 3.12 may pass the normal generation-2 threshold many times
# before enough objects survive. Allow room for two heavy turns (13-20
# generation-1 collections each), even when the first starts above 48.
_GRACE = 48
_MAX_THRESHOLD = 256


class TurnCollectionWindow:
    """Coordinate the process-wide threshold across workers and SDK reloads."""

    def __init__(self):
        self._lock = RLock()
        self._workers = 0
        self._changed = False
        self._full_collections = None
        self._last_middle = None
        self._ceiling = 0

    def __enter__(self):
        with self._lock:
            if (
                not self._workers
                and _SUPPORTED
                and gc.isenabled()
                and gc.get_threshold() == _DEFAULT
            ):
                # Adjacent turns share one allowance. A busy player turn can
                # exhaust it while the normal thresholds are already active.
                # Renew only after a full pass or a normal interval of gen-1
                # collections outside all workers. Keep the absolute cap.
                stats = gc.get_stats()
                full = stats[2]["collections"]
                count = gc.get_count()[2]
                if self._full_collections != full or (
                    self._last_middle is not None
                    and stats[1]["collections"] - self._last_middle >= _DEFAULT[2]
                ):
                    self._full_collections = full
                    self._ceiling = min(count + _GRACE, _MAX_THRESHOLD)
                if count < self._ceiling:
                    gc.set_threshold(_DEFAULT[0], _DEFAULT[1], self._ceiling)
                    self._changed = True
            self._workers += 1

    def __exit__(self, *exc):
        with self._lock:
            self._workers -= 1
            if self._workers:
                return
            if self._changed:
                self._changed = False
                young, middle, old = gc.get_threshold()
                if old == self._ceiling:
                    # Preserve other tuning changes. Automatic collection
                    # retains its normal eligibility and survivor checks.
                    gc.set_threshold(young, middle, _DEFAULT[2])
            if _SUPPORTED:
                self._last_middle = gc.get_stats()[1]["collections"]


AI_TURN_COLLECTION = TurnCollectionWindow()
