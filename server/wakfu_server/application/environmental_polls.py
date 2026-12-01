"""Bound the database work scheduled by exploration readers."""

from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore


class EnvironmentalPolls:
    def __init__(self, *, workers=3, capacity=128):
        self._workers = ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="wakfu-environmental"
        )
        self._capacity = BoundedSemaphore(capacity)

    def submit(self, operation, *args):
        if not self._capacity.acquire(blocking=False):
            return None
        try:
            pending = self._workers.submit(operation, *args)
        except BaseException:
            self._capacity.release()
            raise
        pending.add_done_callback(lambda _: self._capacity.release())
        return pending

    def shutdown(self):
        self._workers.shutdown(cancel_futures=True)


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
            lambda: runtime.flush_positions(
                account_id=account_id, generation=generation, character_id=character_id
            )
        )
        if checkpoint
        else None,
    )
