"""Bound the database work scheduled by exploration readers."""

from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore, Lock


class EnvironmentalPolls:
    def __init__(self, *, workers=3, capacity=128):
        if workers < 1:
            raise ValueError("At least one environmental worker is required")
        self._workers = tuple(
            ThreadPoolExecutor(
                max_workers=1, thread_name_prefix=f"wakfu-environmental-{index}"
            )
            for index in range(workers)
        )
        self._capacity = BoundedSemaphore(capacity)
        self._lock = Lock()
        self._load = [0] * workers
        self._scopes = {}

    def submit(self, operation, *args, scope=None):
        """Serialize a map/instance before SQL without blocking another worker."""
        if not self._capacity.acquire(blocking=False):
            return None
        with self._lock:
            # PostgreSQL uses one advisory lock per map/instance. Keep each
            # active scope on one FIFO and forget it after its last future.
            if scope is not None and scope in self._scopes:
                index, count = self._scopes[scope]
            else:
                index = min(range(len(self._workers)), key=self._load.__getitem__)
                count = 0
            self._load[index] += 1
            if scope is not None:
                self._scopes[scope] = (index, count + 1)

        def release(_):
            with self._lock:
                self._load[index] -= 1
                if scope is not None:
                    remaining = self._scopes[scope][1] - 1
                    if remaining:
                        self._scopes[scope] = (index, remaining)
                    else:
                        del self._scopes[scope]
            self._capacity.release()

        try:
            pending = self._workers[index].submit(operation, *args)
        except BaseException:
            release(None)
            raise
        pending.add_done_callback(release)
        return pending

    def shutdown(self):
        for worker in self._workers:
            worker.shutdown(cancel_futures=True)


def prepare_selected_poll(runtime, identity, location, checkpoint):
    """Revalidate a queued request before reading or settling owned state."""
    from wakfu_server.objectives.environmental_world import (
        prepare_environmental_refresh,
    )
    from wakfu_server.territory_cells import region_at

    account_id, generation, character_id = identity
    world = runtime.WORLD
    current = world.owned_location(character_id, generation, ecology_active=True)
    if current is None or any(
        current[key] != location[key] for key in ("map_id", "instance_id")
    ):
        return None
    try:
        region_id = region_at(current["map_id"], current["x"], current["y"])
    except ValueError:
        region_id = None
    if region_id != location["region_id"]:
        return None
    current["region_id"] = region_id
    return prepare_environmental_refresh(
        runtime.STORE,
        world,
        identity,
        current,
        groups=getattr(runtime, "COMBAT_GROUPS", None),
        background=True,
        checkpoint=(
            (
                lambda: runtime.flush_positions(
                    account_id=account_id,
                    generation=generation,
                    character_id=character_id,
                )
            )
            if checkpoint
            else None
        ),
    )
