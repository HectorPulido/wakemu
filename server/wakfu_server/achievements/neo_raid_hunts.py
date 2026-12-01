"""Native Neo daily and weekly journal settlement from owned original finals."""

import struct
from copy import deepcopy

from . import neo_raid_claims, neo_raid_scope, recurring_missions, storage, wire
from . import neo_raid_contracts as neo
from .recurring_turnin import _last


def _timing(native):
    # Native weekly owns one predicate over thirteen counters. The shared cycle
    # planner owns time only; below this adapter evaluates the exact aggregate.
    return dict(native, cjJ=[dict(row, ckf=[]) for row in native["cjJ"]])


def _offered(quest, scope):
    if quest == neo.WEEKLY:
        return scope.unlocked >= 2
    raid = neo.BY_DAILY.get(quest)
    return (
        raid is not None
        and raid.minimum_unlock <= scope.unlocked
        and raid.dungeon in scope.route_pins()
    )


def accept(db, store, character, quest, *, source):
    """Start an expressly chosen hunt; caller authenticates the selected offer."""
    scope = neo_raid_scope.for_owner(db, character)
    if scope is None or not _offered(quest, scope):
        raise ValueError("This Neo raid hunt is unavailable")
    owner = character["id"]
    before = storage.load_locked(db, owner)
    if neo.INTRODUCTION not in before["completed"]:
        raise ValueError("Finish the Neo raid introduction first")
    native = neo.definition(db, quest, scope.revision)
    now_ms = int(store.now().timestamp() * 1000)
    previous = _last(db, owner, quest)
    previous_cycle = None if previous is None else previous["cycle_index"]
    after, cycle, changed = recurring_missions.begin(
        before,
        _timing(native),
        now_ms=now_ms,
        previous_cycle=previous_cycle,
        policy="fixed_native_anchor_v1",
    )
    if not changed:
        return []
    if quest == neo.WEEKLY:
        for counter in neo.COUNTERS:
            after["variables"][str(counter)] = 0
    if not storage.record_event(
        db,
        owner,
        f"local-neo-hunt:{quest}:{cycle}:accept",
        dict(
            kind="local_neo_hunt_choice_v1",
            owner=owner,
            quest=quest,
            cycle=cycle,
            source=source,
        ),
    ):
        raise ValueError("The Neo hunt acceptance receipt changed")
    db.execute(
        "INSERT INTO character_recurring_mission_cycles "
        "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES (%s,%s,%s,%s)",
        (owner, quest, cycle, now_ms),
    )
    storage.store(db, owner, after)
    reset = []
    if previous_cycle is not None:
        reset.append((13205, struct.pack(">qi", owner, quest)))
        before = recurring_missions.reset(before, native)
    return reset + wire.changes(
        owner,
        before,
        after,
        [],
        [],
        now_ms,
        definitions={quest: native},
    )


def _active(db, native, owner, now_ms):
    row = db.execute(
        "SELECT cycle_index,accepted_at_ms FROM character_recurring_mission_cycles "
        "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s "
        "AND completed_at_ms IS NULL FOR UPDATE",
        (owner, native["d"], neo.recurring_index(native, now_ms)),
    ).fetchone()
    if row is None:
        return None
    receipt = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (owner, f"local-neo-hunt:{native['d']}:{row['cycle_index']}:accept"),
    ).fetchone()
    expected = ("local_neo_hunt_choice_v1", owner, native["d"], row["cycle_index"])
    if (
        receipt is None
        or tuple(
            receipt["payload"].get(key) for key in ("kind", "owner", "quest", "cycle")
        )
        != expected
    ):
        raise ValueError("The Neo hunt has no matching choice receipt")
    return row


def _credit(db, store, character, native, victory, created_ms, now_ms):
    from .service import drain_rewards

    owner, quest = character["id"], native["d"]
    period = _active(db, native, owner, now_ms)
    if period is None or created_ms < period["accepted_at_ms"]:
        return []
    cycle = period["cycle_index"]
    if neo.recurring_index(native, created_ms) != cycle:
        return []
    before = storage.load_locked(db, owner)
    if quest not in before["running"]:
        raise ValueError("The current Neo hunt has no running journal")
    raid = neo.BY_DUNGEON[victory.dungeon]
    occurrence = str(raid.counter)
    after = deepcopy(before)
    if quest == neo.WEEKLY:
        if any(
            before["variables"].get(str(key), 0) not in (0, 1) for key in neo.COUNTERS
        ):
            raise ValueError("The Neo weekly distinct-boss counters changed")
        if after["variables"].get(occurrence, 0):
            return []
        after["variables"][occurrence] = 1
    reward_rows, objectives, completed = [], [], []
    if (
        quest != neo.WEEKLY
        or sum(after["variables"].get(str(key), 0) for key in neo.COUNTERS) >= 4
    ):
        objective = native["cjJ"][0]["d"]
        after, reward_rows, changed = recurring_missions.finish(
            after,
            _timing(native),
            objective,
            now_ms=now_ms,
            accepted_cycle=cycle,
            policy="fixed_native_anchor_v1",
        )
        if not changed or quest not in after["completed"]:
            raise ValueError("The qualifying Neo fight did not finish the hunt")
        objectives, completed = [objective], [quest]
        updated = db.execute(
            "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
            "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s "
            "AND completed_at_ms IS NULL",
            (now_ms, owner, quest, cycle),
        )
        if updated.rowcount != 1:
            raise ValueError("The Neo hunt lost its accepted cycle")
    if not storage.record_event(
        db,
        owner,
        f"local-neo-hunt:{quest}:{cycle}:victory:{raid.boss}",
        dict(
            kind="local_neo_hunt_at_level_v1",
            quest=quest,
            owner=owner,
            cycle=cycle,
            boss=raid.boss,
            fight_id=victory.fight_id,
        ),
    ):
        raise ValueError("The qualifying Neo hunt victory was already credited")
    for reward in reward_rows:
        if not storage.claim_reward(
            db, owner, quest, f"cycle:{cycle}", reward["d"], reward
        ):
            raise ValueError("The Neo hunt reward already exists without completion")
    storage.store(db, owner, after)
    return wire.changes(
        owner,
        before,
        after,
        objectives,
        completed,
        now_ms,
        definitions={quest: native},
    ) + (drain_rewards(db, store, character) if reward_rows else [])


def settle(db, store, character, fight, event):
    """Advance an owner from an authentic, frozen Neo route and party victory."""
    scope = neo_raid_scope.for_owner(db, character)
    if scope is None:
        return []
    victory, packets = neo_raid_claims.record_victory(
        db, store, character, fight, event
    )
    if victory is None or not victory.at_level:
        return packets
    receipt = db.execute(
        "SELECT created_at FROM combat_fights WHERE id=%s AND status='finished'",
        (fight.id,),
    ).fetchone()
    if receipt is None:
        raise ValueError("Neo hunt requires the original fight clock")
    created_ms = int(receipt["created_at"].timestamp() * 1000)
    now_ms = int(store.now().timestamp() * 1000)
    raid = neo.BY_DUNGEON[victory.dungeon]
    for quest in (raid.daily, neo.WEEKLY):
        if _offered(quest, scope):
            packets.extend(
                _credit(
                    db,
                    store,
                    character,
                    neo.definition(db, quest, scope.revision),
                    victory,
                    created_ms,
                    now_ms,
                )
            )
    return packets
