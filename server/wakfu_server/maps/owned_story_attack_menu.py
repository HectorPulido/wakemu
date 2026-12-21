"""Expose manual combat on otherwise untargetable private story rosters."""

import struct


def _active_room(runtime, members, group_id):
    first = members[0]
    with runtime.STORE.connection() as db:
        return db.execute(
            """
            SELECT i.context_route_key AS route_key, s.room_order, g.members,
                   q.configuration->'topology'->'owned_story_controller' AS controller
            FROM dungeon_room_spawn_receipts s
            JOIN dungeon_instances i USING (instance_id)
            JOIN dungeon_room_runs r USING (instance_id)
            JOIN dungeon_runtime_configurations q
              ON q.route_key=i.context_route_key AND q.policy_version=i.context_policy_version
            JOIN combat_groups g ON g.instance_id=s.instance_id
              AND g.map_id=s.asset_map_id AND g.group_id=s.group_id
            WHERE s.instance_id=%s AND s.asset_map_id=%s AND s.group_id=%s
              AND i.status='active' AND r.status='active' AND r.current_room=s.room_order
              AND g.status='available' AND g.fight_id IS NULL
              AND q.configuration->'compiled_plan'->>'policy_mode'='owned-story-instance-v1'
            """,
            (first["instance_id"], first["map_id"], group_id),
        ).fetchone()


def manual_attack_updates(members):
    """Remove native CANT_BE_ATTACKED only for a verified manual encounter."""
    from wakfu_server.combat_ordinary_authority import native_property_catalog

    profiles = native_property_catalog()["npc"]
    if not all(
        actor["id"] < 0
        and not actor.get("environmental_world_action_only")
        and not actor.get("dead")
        and 13 in profiles.get(str(actor["ref"]), {}).get("world_properties", ())
        for actor in members
    ):
        return ()
    return tuple(
        (12447, struct.pack(">qBBB", actor["id"], 0, 13, 2)) for actor in members
    )


def can_batch_public_spawn(first):
    """Only these public groups have no post-spawn menu or ownership queries."""
    return first.get("instance_id") == 0 and first.get("map_id") != 943


def group_packets(runtime, members, *, group_id):
    """Keep the spawn first. The client reapplies breed defaults during spawn."""
    members = tuple(members)
    spawn = ((12608, runtime.owned_scene_spawn_group(members, group_id=group_id)),)
    if not members or can_batch_public_spawn(members[0]):
        return spawn
    if not members[0].get("instance_id"):
        if members[0].get("map_id") == 943:
            from wakfu_server.achievements import kelba_mercenary_smuggler as ferry

            if ferry.waiting_group(runtime.STORE, members, group_id):
                return spawn + manual_attack_updates(members)
        return spawn
    updates = manual_attack_updates(members)
    if not updates:
        return spawn

    room = _active_room(runtime, members, group_id)
    if not room or not room["controller"] or tuple(room["members"]) != members:
        return spawn
    from wakfu_server import owned_story_auto_start
    from wakfu_server.combat_encounter_world_action_start import recognized_route

    controller, order = room["controller"], room["room_order"]
    if (
        recognized_route(room["route_key"])
        or owned_story_auto_start.requirements(controller, order) is not None
        or not any(
            step["kind"] in ("room_victory", "room_defeat")
            and step["reference"] == order
            for step in controller["steps"]
        )
    ):
        return spawn

    return spawn + updates


_NATIVE_GROUP_PACKETS = group_packets
