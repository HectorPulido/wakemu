"""Open the weekly Red Eyes challenge from the real D150 clue delivery."""

import struct

from . import lifecycle, recurring_missions, storage, wire
from .recurring_turnin import _last

QUEST = 4486
CLUE = 9186
PASSAGE = 9187
VICTORY = 9188
POLICY = "fixed_native_anchor_v1"
ANCHOR_MS = 345_600_000
WEEK_MS = 604_800_000

_DUNGEON = 150
_DUNGEON_MAP = 296
_STONE = 26511
_STONE_SOURCE = 1750


def enabled(db):
    """The locally published weekly requires an explicit boolean setting."""
    return (
        db.execute(
            "SELECT 1 FROM settings WHERE name='red_eyes_weekly_enabled' AND value='true'::jsonb"
        ).fetchone()
        is not None
    )


def current_week(now_ms):
    if type(now_ms) is not int or now_ms < ANCHOR_MS:
        raise ValueError("Invalid Red Eyes weekly time")
    return (now_ms - ANCHOR_MS) // WEEK_MS


def definition(db):
    row = lifecycle._native(db, (QUEST,)).get(QUEST, {})
    objectives = tuple((obj["d"], obj["ckc"], obj["cke"]) for obj in row.get("cjJ", ()))
    if (row.get("cjT"), row.get("cjU"), row.get("aqb"), row.get("cjI")) != (
        ANCHOR_MS,
        WEEK_MS // 1000,
        False,
        "",
    ) or objectives != (
        (CLUE, "", ""),
        (PASSAGE, "IsAchievementObjectiveComplete(9186)", ""),
        (VICTORY, "IsAchievementObjectiveComplete(9187)", ""),
    ):
        raise ValueError("Native Red Eyes weekly definition changed")
    return row


def _clue_key(week, instance_id=None):
    key = f"red-eyes:{week}:clue"
    return key if instance_id is None else f"{key}:run:{instance_id}"


def current_clue(db, store, character, *, instance_id=None):
    """Return the current unfinished weekly clue for this owner and run."""
    week = current_week(int(store.now().timestamp() * 1000))
    owner = character["id"]
    row = db.execute(
        "SELECT e.payload FROM character_recurring_mission_cycles c "
        "JOIN character_achievement_events e USING(character_id) "
        "WHERE c.character_id=%s AND c.definition_id=%s AND c.cycle_index=%s "
        "AND c.completed_at_ms IS NULL AND e.event_key=%s",
        (owner, QUEST, week, _clue_key(week, instance_id)),
    ).fetchone()
    if row is None:
        return None
    clue = row["payload"]
    if (
        clue.get("kind") != "red_eyes_native_dungeon_clue"
        or clue.get("owner") != owner
        or clue.get("account_id") != character["account_id"]
        or clue.get("week") != week
        or (instance_id is not None and clue.get("instance_id") != instance_id)
    ):
        return None
    return clue


def settle_clue(db, store, character, fight_id):
    """Use the awarded quest-pocket item and the frozen normal encounter proof."""
    owner = character["id"]
    instance = character.get("instance_id", 0)
    if character.get("map_id") != _DUNGEON_MAP or instance <= 0:
        return []
    now_ms = int(store.now().timestamp() * 1000)
    week = current_week(now_ms)
    receipt = db.execute(
        "SELECT d.snapshot->>'stasis_level' AS stasis FROM fight_drop_delivery_receipts l "
        "JOIN fight_drop_attempt_receipts a USING(fight_id,character_id,defeated_actor_id,drop_row_index,attempt_index) "
        "JOIN dungeon_encounter_difficulties d USING(fight_id) "
        "JOIN dungeon_room_encounters e USING(fight_id,instance_id) "
        "JOIN dungeon_instances i USING(instance_id) "
        "JOIN dungeon_room_runs r USING(instance_id) "
        "JOIN dungeon_instance_members m USING(instance_id,character_id) "
        "JOIN combat_fight_participants p USING(fight_id,character_id) "
        "WHERE l.fight_id=%s AND l.character_id=%s AND p.account_id=%s "
        "AND i.instance_id=%s AND i.definition_id=%s AND i.context_route_key='native_dungeon_150' "
        "AND e.room_order=4 AND e.encounter_scope='main' AND e.status='victory' "
        "AND e.player_team=p.team AND r.status='completed' AND m.status='active' "
        "AND l.item_reference=%s AND l.inventory_quantity>0 AND a.item_reference=l.item_reference "
        "AND a.monster_reference=%s AND a.success AND (d.snapshot->>'stasis_level')::integer>=3 "
        "AND l.created_at>=to_timestamp(%s) AND l.created_at<to_timestamp(%s) LIMIT 1",
        (
            fight_id,
            owner,
            character["account_id"],
            instance,
            _DUNGEON,
            _STONE,
            _STONE_SOURCE,
            (ANCHOR_MS + week * WEEK_MS) // 1000,
            (ANCHOR_MS + (week + 1) * WEEK_MS) // 1000,
        ),
    ).fetchone()
    if receipt is None:
        return []

    proof = dict(
        kind="red_eyes_native_dungeon_clue",
        owner=owner,
        account_id=character["account_id"],
        week=week,
        instance_id=instance,
        fight_id=fight_id,
        stasis=int(receipt["stasis"]),
    )
    before = storage.load_locked(db, owner)
    previous = _last(db, owner, QUEST)
    if previous is not None and previous["cycle_index"] >= week:
        if (
            previous["cycle_index"] == week
            and previous["completed_at_ms"] is None
            and QUEST in before["running"]
            and CLUE in before["objectives"]
        ):
            # A new real run can retry the passage without crediting 9186 again.
            storage.record_event(db, owner, _clue_key(week, instance), proof)
        return []
    if previous is None and (
        QUEST in before["running"] or QUEST in before["completed"]
    ):
        return []
    native = definition(db)
    started, _, _ = recurring_missions.begin(
        before,
        native,
        now_ms=now_ms,
        previous_cycle=None if previous is None else previous["cycle_index"],
        policy=POLICY,
    )
    after, _, changed = recurring_missions.finish(
        started, native, CLUE, now_ms=now_ms, accepted_cycle=week, policy=POLICY
    )
    if not changed or not storage.record_event(db, owner, _clue_key(week), proof):
        raise ValueError("Red Eyes clue receipt lacks a new weekly objective")
    storage.record_event(db, owner, _clue_key(week, instance), proof)
    db.execute(
        "INSERT INTO character_recurring_mission_cycles "
        "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES (%s,%s,%s,%s)",
        (owner, QUEST, week, now_ms),
    )
    storage.store(db, owner, after)
    packets = []
    if previous is not None:
        packets.append((13205, struct.pack(">qi", owner, QUEST)))
        before = recurring_missions.reset(before, native)
    packets.extend(
        wire.changes(
            owner,
            before,
            started,
            [],
            [],
            now_ms,
            definitions={QUEST: native},
            already_reset=(QUEST,) if previous is not None else (),
        )
    )
    packets.extend(wire.changes(owner, started, after, [CLUE], [], now_ms))
    return packets
