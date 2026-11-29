"""Qualify Moon Relic objectives from the two paid steles in a winning final."""

from wakfu_server import dungeon_stele_states

from . import mission_toolkit

EVENT_KIND = "moon_relic_stele_pair_completed"

# Dungeon: (map, object, stele, original boss, ordered difficulties, first objective).
FINALS = {
    104: (1000, 34869, 22, 3865, (69, 70, 71), 5762),
    106: (1007, 34871, 24, 3864, (75, 76, 77), 5769),
    109: (1006, 34872, 25, 3866, (78, 79, 80), 5775),
    110: (1054, 34870, 23, 3971, (72, 73, 74), 5772),
}


def _final(db, character, fight_id, dungeon, map_id, object_id, stele_id):
    return db.execute(
        """SELECT s.snapshot, c.configuration, e.player_team, e.instance_id
        FROM dungeon_room_encounters e
        JOIN dungeon_instances i USING(instance_id)
        JOIN dungeon_room_runs r USING(instance_id)
        JOIN dungeon_room_spawn_receipts a ON a.instance_id=e.instance_id
          AND a.room_order=e.room_order
        JOIN dungeon_stele_encounters s
          ON s.fight_id=e.fight_id AND s.instance_id=e.instance_id
        JOIN dungeon_stele_placements t ON t.map_id=%s AND t.object_id=%s
          AND t.stele_id=%s
        JOIN dungeon_stele_definitions c ON c.stele_id=t.stele_id
        JOIN combat_fight_participants p ON p.fight_id=e.fight_id
          AND p.character_id=%s AND p.account_id=%s AND p.team=e.player_team
        JOIN dungeon_instance_members m ON m.instance_id=i.instance_id
          AND m.party_id=i.party_id AND m.character_id=p.character_id
        WHERE a.asset_map_id=t.map_id AND e.fight_id=%s AND e.instance_id=%s
          AND i.definition_id=%s AND r.status='completed'
          AND i.context_route_key=%s AND e.encounter_scope='main'
          AND e.status='victory' AND e.room_order=jsonb_array_length(r.rooms)
          AND e.result @> '{"victory":true,"completed":true}'::jsonb
          AND e.result->'qualified' IS DISTINCT FROM 'false'::jsonb""",
        (
            map_id,
            object_id,
            stele_id,
            character["id"],
            character["account_id"],
            fight_id,
            character["instance_id"],
            dungeon,
            f"native_dungeon_{dungeon}",
        ),
    ).fetchone()


def _objective(row, receipt, *, fight_id, boss_id, profile):
    _, _, stele_id, _, difficulties, first_objective = profile
    snapshot = row["snapshot"]
    if (
        snapshot["schema"] != 1
        or snapshot["fight_id"] != fight_id
        or snapshot["instance_id"] != row["instance_id"]
        or snapshot["player_team"] != row["player_team"]
        or len(snapshot["selections"]) != 1
        or receipt.get("policy") != dungeon_stele_states.POLICY
        or receipt.get("fight_id") != fight_id
        or receipt.get("initialized") is not True
        or receipt.get("actor_ids") != [boss_id]
        or receipt.get("snapshot_sha256") != dungeon_stele_states._digest(snapshot)
    ):
        return None
    (selection,) = snapshot["selections"]
    if selection["stele_id"] != stele_id or selection["eligible_rewards"] is not True:
        return None
    first, second, third = difficulties
    pairs = ([first, second], [second, third], [first, third])
    selected = selection["difficulty_ids"]
    if selected not in pairs:
        return None
    config = row["configuration"]
    state_ids = sorted(
        option["state_id"]
        for option in config["difficulties"]
        if option["id"] in selected
    )
    if (
        len(state_ids) != 2
        or selection["source_sha256"] != config["source_sha256"]
        or sorted(selection["state_ids"]) != state_ids
        or receipt.get("state_ids") != state_ids
    ):
        return None
    return first_objective + pairs.index(selected)


def settle(db, store, character, fight, event):
    """Consume a committed winning final and its matching applied stele states.

    The caller already authenticated the winner and verified the actual
    defeated original roster. The immutable fight and dungeon receipts add
    the proof that this exact pair was applied before combat started.
    """
    dungeon = event["completed_dungeon_id"]
    profile = FINALS.get(dungeon)
    if (
        profile is None
        or not character.get("instance_id")
        or fight.phase != "finished"
        or fight.winner not in (0, 1)
    ):
        return []
    map_id, object_id, stele_id, boss, _, _ = profile
    if character["map_id"] != map_id or event["fight_id"] != fight.id:
        return []
    bosses = [
        identity for identity, breed in event["original_monsters"] if breed == boss
    ]
    receipt = getattr(fight, "native_dungeon_stele_receipt", None)
    if len(bosses) != 1 or not isinstance(receipt, dict):
        return []
    row = _final(db, character, fight.id, dungeon, map_id, object_id, stele_id)
    if row is None or row["player_team"] != fight.winner:
        return []
    objective = _objective(
        row, receipt, fight_id=fight.id, boss_id=bosses[0], profile=profile
    )
    if objective is None:
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"fight:{fight.id}",
        kind=EVENT_KIND,
        reference=objective,
    )
