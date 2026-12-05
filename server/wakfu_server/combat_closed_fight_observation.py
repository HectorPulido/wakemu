"""Weak-only observation seam for closed combat transactions.

Registry removals publish bounded, ownership-free rows so diagnostics can
report whether a closed fight graph was actually released. Rows hold weak
references only: observation never extends object lifetimes and the store is
capped so a burst of closures cannot grow memory without bound.
"""

import os
import threading
import weakref
from collections import deque

ENABLED = os.environ.get("WAKFU_COMBAT_CLOSED_FIGHT_OBSERVATION", "0") == "1"

_MAX_ROWS = 16

_ROWS = deque(maxlen=_MAX_ROWS)
_LOCK = threading.Lock()


def _weak(obj):
    try:
        return weakref.ref(obj)
    except TypeError:
        return None


def _alive(ref):
    return ref is not None and ref() is not None


def record_removed(registry, shared):
    """Record one Registry._remove_locked closure without owning its graph."""
    if not ENABLED:
        return
    try:
        fight = getattr(shared, "fight", None)
        row = dict(
            fight_id=getattr(fight, "id", None),
            fight_ref=_weak(fight),
            runtime_ref=_weak(getattr(shared, "runtime", None)),
            registry_counts_at_removal=dict(
                fights=len(registry.fights),
                actors=len(registry.by_actor),
                characters=len(registry.by_character),
            ),
        )
    except Exception:
        # Observation must never interfere with committed removals.
        return
    with _LOCK:
        _ROWS.append(row)


def snapshot():
    """Return removed-row liveness as of call time, or None when unavailable."""
    if not ENABLED:
        return None
    with _LOCK:
        rows = list(_ROWS)
    if not rows:
        return None
    return {
        "removed": [
            dict(
                fight_id=row["fight_id"],
                fight_alive=_alive(row["fight_ref"]),
                runtime_alive=_alive(row["runtime_ref"]),
                registry_counts_at_removal=dict(row["registry_counts_at_removal"]),
            )
            for row in rows
        ]
    }
