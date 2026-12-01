"""Bounded dynamic hydration after movement loads native scene partitions.

Native Vc/Ve partitions are 18 cells square with a 3x3 visible neighborhood.
Updates to unloaded objects are discarded by cEX/bEG and cdy removes their
registry entries on unload. Replay dynamic state while an accepted walk loads
its partitions; never continuously resend a whole map or its base geometry.
"""

import math
import weakref
from collections import defaultdict
from functools import lru_cache
from wakfu_server import world_static, dungeon_instances
from .movement import _default_native, _release_native


def _coordinates(position):
    # Full characters include binary inventory and achievement sections.
    return (
        (position["x"], position["y"]) if isinstance(position, dict) else position[:2]
    )


def chunk(position):
    return tuple(
        _default_native().call("navigation.chunk", position=_coordinates(position))
    )


def neighborhood(center):
    return frozenset(
        tuple(row)
        for row in _default_native().call("navigation.neighborhood", center=center)
    )


def _object_partitions(rows):
    grouped = defaultdict(list)
    for row in rows:
        grouped[chunk((row["x"], row["y"]))].append(row["id"])
    return {region: tuple(ids) for region, ids in grouped.items()}


@lru_cache(maxsize=128)
def _installed_object_partitions(map_id):
    return _object_partitions(world_static.objects(map_id))


def nearby_object_ids(map_id, center, object_provider):
    """Reuse the installed placement index for every peer in the same map."""
    partitions = (
        _installed_object_partitions(map_id)
        if object_provider is world_static._IMMUTABLE_OBJECT_PROVIDER
        else _object_partitions(object_provider(map_id))
    )
    return {
        identity
        for region in neighborhood(center)
        for identity in partitions.get(region, ())
    }


def _chunk_snapshots(map_id, selected_chunk, entrances):
    from .scene_wire_native import selected_snapshots

    return selected_snapshots(map_id, (selected_chunk,), entrances)


def dynamic_snapshots(map_id, chunks):
    """Select all loaded partitions in one native immutable-index lookup."""
    from .scene_wire_native import selected_snapshots

    return selected_snapshots(
        map_id, chunks, dungeon_instances.entry_object_ids(map_id)
    )


def snapshot_ids(bodies):
    from .scene_wire_native import snapshot_ids as native_snapshot_ids

    return native_snapshot_ids(bodies)


def refresh_snapshots(body):
    from .scene_wire_native import refresh_snapshots as native_refresh_snapshots

    return native_refresh_snapshots(body)


class SceneSync:
    """Socket/catalog adapter for a Rust-owned finite replay schedule."""

    def __init__(self, *, native=None):
        self._spatial = _default_native() if native is None else native
        self._handle = self._spatial.call("navigation.scene_new")["handle"]
        self._last_poll = None
        self._last_regions = frozenset()
        self._retry_regions = None
        self._finalizer = weakref.finalize(
            self, _release_native, self._spatial, "navigation.scene_drop", self._handle
        )

    def _state(self):
        return self._spatial.call("navigation.scene_state", handle=self._handle)

    @property
    def identity(self):
        identity = self._state()["identity"]
        return None if identity is None else tuple(identity)

    @property
    def pending(self):
        return {
            due: frozenset(tuple(region) for region in regions)
            for due, regions in self._state()["pending"]
        }

    @property
    def last_regions(self):
        return self._last_regions

    def clear(self):
        self._spatial.call("navigation.scene_clear", handle=self._handle)
        self._last_poll = None
        self._last_regions = frozenset()
        self._retry_regions = None

    def retry_last(self):
        """Retain already-drained checkpoints after optional database pressure."""
        if self._last_poll is not None and self._last_regions:
            self._retry_regions = (self._last_poll[:2], self._last_regions)

    def arm(self, map_id, instance_id, steps, now):
        self._spatial.call(
            "navigation.scene_arm",
            handle=self._handle,
            map_id=map_id,
            instance_id=instance_id,
            steps=[_coordinates(step) for step in steps],
            now=now,
        )
        self._last_poll = None

    def poll(self, map_id, instance_id, now):
        # Native scene deadlines are whole seconds. Once drained, the same
        # scope cannot gain due work in this second unless arm() is called.
        if not math.isfinite(now):
            raise ValueError("Invalid scene poll clock")
        checkpoint = (map_id, instance_id, math.floor(now))
        regions = frozenset()
        if checkpoint != self._last_poll:
            result = self._spatial.call(
                "navigation.scene_poll",
                handle=self._handle,
                map_id=map_id,
                instance_id=instance_id,
                now=now,
            )
            self._last_poll = checkpoint
            regions = frozenset(tuple(region) for region in result["regions"])
        if self._retry_regions is not None:
            retry_scope, retry_regions = self._retry_regions
            self._retry_regions = None
            if retry_scope == checkpoint[:2]:
                regions |= retry_regions
        self._last_regions = regions
        return (
            dynamic_snapshots(map_id, self._last_regions) if self._last_regions else ()
        )
