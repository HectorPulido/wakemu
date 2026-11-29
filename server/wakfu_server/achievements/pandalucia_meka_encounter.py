"""Owner-only local Mecha encounter unlocked by the completed library search."""

from . import source_quest_encounters as source


BINDING = source.PANDALUCIA_LIBRARY_ENCOUNTER
MAP = 516
BOOK = 31934
APPROACHES = frozenset(((7, -361, 0), (8, -361, 0)))


def validate_binding(row):
    """Pin the actual library source without taking over its timed action."""
    entry = row["source"]
    action = row["action"]
    if (
        row["mode"] != "encounter"
        or row["quest_id"] != 4661
        or row["objective_id"] != 9584
        or (entry["map_id"], entry["id"], entry["descriptor_id"]) != (MAP, BOOK, 1406)
        or (entry["x"], entry["y"], entry["z"]) != (8, -362, 0)
        or entry["type"] != "GenericActivableInteractiveElement"
        or {tuple(point) for point in row["approaches"]} != APPROACHES
        or row["native_occupation_ms"] != 3000
        or row["scenario"] is not None
        or action["wire_action"] != 2
        or [
            (effect["action_reference"], effect["effect_type"], effect["parameters"])
            for effect in action["effects"]
        ]
        != [(3206, 1, ["false"])]
        or row["roster"]
        != [{"reference": 2350, "count": 1}, {"reference": 2351, "count": 1}]
    ):
        raise ValueError("Local library encounter differs from its reviewed source")


def at_site(location):
    return (
        location["map_id"] == MAP
        and location["instance_id"] > 0
        and (
            location["x"],
            location["y"],
            location["z"],
        )
        in APPROACHES
    )


def owner_group(db, character, generation, monsters, group_key):
    """Qualify the exact source-owned group inside its current Tower visit."""
    from wakfu_server.pandalucia_library import active_tower_member

    if (
        group_key[:2] != (MAP, character["instance_id"])
        or character["map_id"] != MAP
        or not character["instance_id"]
    ):
        return False
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], source._spawn_key({"id": BINDING}, character["instance_id"])),
    ).fetchone()
    if saved is None or saved["payload"].get("group_key") != list(group_key):
        return False
    payload = saved["payload"]
    if (
        payload.get("schema") != source.SCHEMA
        or payload.get("binding") != BINDING
        or payload.get("owner") != character["id"]
        or payload.get("members") != list(monsters)
        or not active_tower_member(db, character, generation)
    ):
        raise ValueError("Library combat requires its original owned Tower group")
    return True


def available(db, instance_id):
    """Project the independent personal group alongside native Tower rooms."""
    from wakfu_server.pandalucia_library import TOWER_ROUTE

    if instance_id <= 0:
        return ()
    return db.execute(
        "SELECT g.* FROM combat_groups g JOIN dungeon_instances i USING(instance_id) "
        "JOIN dungeon_instance_members m USING(instance_id,party_id) "
        "JOIN character_achievement_events e ON e.character_id=m.character_id "
        "WHERE g.map_id=%s AND g.instance_id=%s AND g.status='available' "
        "AND i.status='active' AND m.status='active' AND i.context_route_key=%s "
        "AND (i.definition_id,i.template_id,i.start_map_id)=(10,13,516) "
        "AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id)=(508,18036,1083) "
        "AND e.event_key=%s AND e.payload->>'schema'=%s AND e.payload->>'binding'=%s "
        "AND e.payload->'owner'=to_jsonb(m.character_id) "
        "AND e.payload->'group_key'=jsonb_build_array(g.map_id,g.instance_id,g.group_id) "
        "AND e.payload->'members'=g.members ORDER BY g.group_id",
        (
            MAP,
            instance_id,
            TOWER_ROUTE,
            source._spawn_key({"id": BINDING}, instance_id),
            source.SCHEMA,
            BINDING,
        ),
    ).fetchall()


def requires_normal_victory(db, character_id, fight_id):
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND "
            "event_key=%s AND payload->>'schema'=%s AND payload->>'binding'=%s",
            (character_id, f"quest-source-fight:{fight_id}", source.SCHEMA, BINDING),
        ).fetchone()
        is not None
    )


def poll(store, groups, account_id, generation, location):
    """Publish the retained personal encounter only near the finished book."""
    from wakfu_server.combat_monster_world import spawn_group
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.guild_haven_world import scene_context
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.pandalucia_library import active_tower_member

    if not at_site(location):
        return ()
    row = next((row for row in source._all_bindings() if row["id"] == BINDING), None)
    if row is None:
        return ()
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        character = store.character(account_id, location["id"], db)
        if (
            not at_site(character)
            or not active_tower_member(db, character, generation)
            or source._publication(db, row) is None
        ):
            return ()
        _guard(db, character["id"])
        if source._eligible(db, store, character, row) is None:
            return ()
        prior = db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (character["id"], source._spawn_key(row, character["instance_id"])),
        ).fetchone()
        if prior is not None:
            return ()
        try:
            with db.transaction():
                receipt = source._spawn(db, store, groups, character, row)
        except source.SourceFormationUnavailable:
            return ()
    return (
        (
            12608,
            spawn_group(
                receipt["members"],
                group_id=receipt["group_key"][2],
                world_context=scene_context(store, *receipt["group_key"][:2]),
            ),
        ),
    )
