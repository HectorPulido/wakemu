"""Require a first playable population before admitting a regional participant."""

from dataclasses import dataclass
from enum import Enum, auto
from functools import lru_cache


class Admission(Enum):
    READY = auto()
    WAITING = auto()
    DEPLETED = auto()


@dataclass
class _Retry:
    failures: int = 0
    next_at_ms: int = 0


@lru_cache(maxsize=256)
def _retry(instance_id, started_at_ms, profile_key):
    # Only a throttle. The caller holds the map/instance lock. Restart or
    # eviction can allow an earlier attempt, never authorize a replacement.
    return _Retry()


def _resource_state(db, event, minimum):
    return db.execute(
        """SELECT EXISTS (SELECT 1 FROM environmental_profile_resource_population
                            WHERE profile_key=%s AND version=%s) AS managed,
           EXISTS (SELECT 1 FROM environmental_owned_resources WHERE instance_id=%s) AS born,
           EXISTS (SELECT 1 FROM environmental_owned_resources
                    WHERE instance_id=%s AND retired_at_ms IS NULL OFFSET %s) AS available""",
        (
            event["profile_key"],
            event["version"],
            event["instance_id"],
            event["instance_id"],
            minimum - 1,
        ),
    ).fetchone()


def _group_state(db, event, profile):
    return db.execute(
        """SELECT (EXISTS (SELECT 1 FROM environmental_profile_group_population
                            WHERE profile_key=%s AND version=%s)
                 OR EXISTS (SELECT 1 FROM environmental_random_roster_bindings
                            WHERE scenario_id=%s AND map_id=%s AND region_id=%s)) AS managed,
           EXISTS (SELECT 1 FROM environmental_owned_groups WHERE instance_id=%s) AS born,
           EXISTS (SELECT 1 FROM environmental_owned_groups o JOIN combat_groups g
                    ON (g.map_id,g.instance_id,g.group_id)=(o.map_id,o.world_instance_id,o.group_id)
                   WHERE o.instance_id=%s AND o.retired_at_ms IS NULL
                     AND g.status!='defeated') AS available""",
        (
            event["profile_key"],
            event["version"],
            profile["native_scenario_id"],
            event["map_id"],
            event["region_id"],
            event["instance_id"],
            event["instance_id"],
        ),
    ).fetchone()


def prepare(db, event, profile, *, groups, scheduled, now_ms):
    """Called after eligibility checks and under the environmental scope lock.

    Unmanaged objectives keep their independent producers. A depleted event
    remains visible to existing participants and keeps its exact progress.
    """
    if event["state"] != "active":
        return Admission.READY
    family = profile["family"]
    if family == "resource_collect":
        state = _resource_state(db, event, profile["minimum_contribution"])
    elif family in ("monster_defeat", "group_defeat", "monster_destroy"):
        state = _group_state(db, event, profile)
        if not state["managed"] and family != "monster_destroy":
            from .environmental_groups import bind_available

            bind_available(db, event)
    else:
        return Admission.READY
    if state["born"]:
        return Admission.READY if state["available"] else Admission.DEPLETED
    if not state["managed"]:
        return Admission.READY
    if family != "resource_collect" and groups is None:
        return Admission.WAITING

    retry = _retry(event["instance_id"], event["started_at_ms"], event["profile_key"])
    if now_ms < retry.next_at_ms:
        return Admission.WAITING
    if family == "resource_collect":
        from .environmental_resource_population import populate

        created = populate(db, event, now_ms=now_ms)
    else:
        from .environmental_group_population import populate

        created = populate(db, event, groups, now_ms=now_ms)
    if created:
        return Admission.READY

    # Share retries across players and heroes. Give transient cell locks and
    # busy position snapshots time to clear. Only a never-born scheduled event
    # can release its slot early. A standalone window has no successor.
    retry.failures += 1
    retry.next_at_ms = now_ms + min(20_000, retry.failures * 2_000)
    if scheduled and retry.failures >= 4:
        from .environmental_storage import cancel

        cancel(
            db,
            event["instance_id"],
            reason="initial_population_unavailable",
            now_ms=now_ms,
        )
    return Admission.WAITING
