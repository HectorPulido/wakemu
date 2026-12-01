"""Publish durable regional populations without applying character bonuses."""

from collections import OrderedDict
from concurrent.futures import Future
from threading import Lock
from time import monotonic
from types import MappingProxyType

from . import ecology_population, planting_cells, territory_cells


_PUBLICATION_TTL_SECONDS = 1.0
_PUBLICATION_SCOPES = 64
_publication_lock = Lock()
_published_populations = OrderedDict()
_population_reads = {}


def population_region(map_id, x, y, z):
    """Use regional XY ownership, or certify exact native unassigned terrain.

    Missing region-grid coverage alone is unknown. Only an existing exact XYZ
    native surface with the explicit -1 sentinel certifies no ecosystem owner.
    """
    if any(type(value) is not int for value in (map_id, x, y, z)):
        raise ValueError("Invalid native ecology position")
    try:
        return {"region_id": territory_cells.region_at(map_id, x, y)}
    except ValueError as missing_region:
        cell = planting_cells.surface(map_id, x, y, z)
        region_id = cell.get("region_id")
        if type(region_id) is int and region_id == -1:
            return {"region_id": -1}
        raise ValueError("Unresolved native ecology ownership") from missing_region


def _read_population(store, map_id, instance_id):
    with store.connection() as db:
        population = ecology_population.snapshot(
            db, map_id, instance_id, locate=population_region, exclude_unassigned=True
        )
    if not population["complete"]:
        raise ValueError("Regional ecology population is incomplete")
    return population["regions"]


def _population_for_publication(store, map_id, instance_id):
    scope = (id(store), map_id, instance_id)
    with _publication_lock:
        cached = _published_populations.get(scope)
        if cached is not None and cached[1] > monotonic():
            _published_populations.move_to_end(scope)
            return cached[2]
        pending = _population_reads.get(scope)
        leader = pending is None
        if leader:
            pending = _population_reads[scope] = Future()
    if not leader:
        return pending.result()

    try:
        regions = _read_population(store, map_id, instance_id)
        snapshot = MappingProxyType(
            {
                region: MappingProxyType(
                    {kind: tuple(counts.items()) for kind, counts in kinds.items()}
                )
                for region, kinds in regions.items()
            }
        )
        with _publication_lock:
            # Keep the store identity alive while its completed entry can be reused.
            _published_populations[scope] = (
                store,
                monotonic() + _PUBLICATION_TTL_SECONDS,
                snapshot,
            )
            _published_populations.move_to_end(scope)
            if len(_published_populations) > _PUBLICATION_SCOPES:
                _published_populations.popitem(last=False)
        pending.set_result(snapshot)
        return snapshot
    except BaseException as error:
        pending.set_exception(error)
        raise
    finally:
        with _publication_lock:
            del _population_reads[scope]


def packet(store, character, *, open_test_policy=False, share_population=False):
    map_id = character["map_id"]
    instance_id = character.get("instance_id", 0)
    region_id = territory_cells.region_at(map_id, character["x"], character["y"])
    if share_population:
        # This short-lived observation is only for the public HUD. Eligibility,
        # ecology actions and owner-specific reconciliation keep their own reads.
        regions = _population_for_publication(store, map_id, instance_id)
    else:
        regions = _read_population(store, map_id, instance_id)
    counts = regions.get(region_id, {})
    return planting_cells.region_context(
        character,
        region_id,
        monster_counts=dict(counts.get("monster", {})),
        plant_counts=dict(counts.get("plant", {})),
        open_test_policy=open_test_policy,
    )
