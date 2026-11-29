"""Qualify the two Wrath journal rounds from authentic native dungeon finals."""

from wakfu_server import dungeon_difficulty

from . import mission_toolkit

EVENT_KIND = "ogrest_wrath_dungeon_completed"

# Native dungeon: (child quest, objective, interior map, minimum Stasis).
ROUNDS = {
    34: (3798, 7836, 466, 4),
    41: (3798, 7837, 467, 4),
    122: (3798, 7838, 1126, 4),
    123: (3798, 7839, 1127, 4),
    124: (3798, 7840, 1128, 4),
    121: (3799, 7846, 1129, 3),
    126: (3799, 7847, 1130, 3),
    127: (3799, 7848, 1131, 3),
    129: (3799, 7849, 1132, 3),
    128: (3799, 7850, 1133, 3),
}


def _final(db, character, fight_id, dungeon):
    return db.execute(
        """SELECT e.instance_id,d.selection_revision,d.snapshot
        FROM dungeon_room_encounters e
        JOIN dungeon_instances i USING(instance_id)
        JOIN dungeon_room_runs r USING(instance_id)
        JOIN dungeon_encounter_difficulties d
          ON d.fight_id=e.fight_id AND d.instance_id=e.instance_id
        JOIN combat_fights f ON f.id=e.fight_id
        JOIN combat_fight_participants p ON p.fight_id=f.id AND p.character_id=%s
          AND p.account_id=%s AND p.team=e.player_team
        JOIN dungeon_instance_members m
          ON m.instance_id=i.instance_id AND m.party_id=i.party_id
          AND m.character_id=p.character_id
        WHERE e.fight_id=%s AND e.instance_id=%s AND i.definition_id=%s
          AND i.context_route_key=%s AND i.start_map_id=%s
          AND f.status='finished' AND f.fight_kind='pve'
          AND e.encounter_scope='main' AND e.status='victory'
          AND r.status='completed' AND e.room_order=jsonb_array_length(r.rooms)
          AND e.result @> '{"victory":true,"completed":true}'::jsonb
          AND e.result->'qualified' IS DISTINCT FROM 'false'::jsonb""",
        (
            character["id"],
            character["account_id"],
            fight_id,
            character["instance_id"],
            dungeon,
            f"native_dungeon_{dungeon}",
            character["map_id"],
        ),
    ).fetchone()


def _qualified(row, native, level, minimum):
    if row is None or not native.get("difficulty_available", False):
        return False
    snapshot = row["snapshot"]
    if (
        not isinstance(snapshot, dict)
        or snapshot.get("schema_version") != 1
        or snapshot.get("instance_id") != row["instance_id"]
        or snapshot.get("selection_revision") != row["selection_revision"]
        or snapshot.get("profile_key") != native["profile_key"]
    ):
        return False
    stasis = snapshot.get("stasis_level")
    if (
        type(stasis) is not int
        or not max(minimum, native["minimum_stasis"]) <= stasis <= 10
    ):
        return False
    ceiling = dungeon_difficulty.ceiling_band(native["native_level"])
    # Match the established at-level interpretation for the native Modulox
    # objectives. Combat level and leaderboard selection are independent.
    return type(level) is int and 0 < level <= ceiling


def settle(db, store, character, fight, event, before):
    """Called after durable room completion by the owned combat settlement."""
    dungeon = event["completed_dungeon_id"]
    declaration = ROUNDS.get(dungeon)
    if declaration is None:
        return []
    quest, objective, map_id, minimum = declaration
    if (
        3797 not in before["running"]
        or quest not in before["running"]
        or objective in before["objectives"]
        or character["map_id"] != map_id
        or character.get("instance_id", 0) <= 0
        or fight.phase != "finished"
        or type(fight.winner) is not int
        or fight.winner not in (0, 1)
    ):
        return []
    actor = fight.actors.get(character["id"])
    if (
        actor is None
        or actor.controlled is not True
        or actor.owner_id != character["account_id"]
        or actor.team != fight.winner
        or getattr(actor, "pve_withdrawn", False)
    ):
        return []
    row = _final(db, character, fight.id, dungeon)
    if row is None or not _qualified(
        row, dungeon_difficulty.definition(db, dungeon), actor.effective_level, minimum
    ):
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"fight:{fight.id}",
        kind=EVENT_KIND,
        reference=dungeon,
    )
