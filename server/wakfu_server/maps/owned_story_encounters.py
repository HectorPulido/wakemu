"""Compile explicit multi-room story formations on bounded native terrain.

Original stats and spells remain the native monster catalog's responsibility.
This module only reviews species/counts and native arena cells; it never starts
an encounter, advances a room or converts an animation into a combat victory.
"""

from wakfu_server.combat_geometry import reachable

SCHEMA = "owned-story-encounters-v1"
BOVIS_MIMI_INTRO = "bovis-mimi-intro-finished"


def passive_target(reference, native):
    """Qualify a stationary native target with no combat actions."""
    stats = native["statistics"]
    return (
        native["ref"] == reference
        and not native["native_abilities"]
        and all(stats.get(stat) == {"base": 0, "per_level": 0} for stat in ("AP", "MP"))
        and stats.get("HP", {}).get("base", 0) > 0
    )


def _nileza_inert_target(document, room, native):
    """Exact no-book actor exception for the one native 524 key-source room."""
    stats = native.get("statistics", {})
    return (
        document.get("id") == "frigost-nileza-vault"
        and document.get("map_id") == 524
        and room.get("order") == 1
        and room.get("native_inert_combat_targets") == [2392]
        and room.get("passive_targets", []) == [2392]
        and native.get("ref") == 2392
        and native.get("min_level") == native.get("max_level") == 4
        and not native.get("native_abilities")
        and stats.get("AP") == {"base": 6, "per_level": 0.0}
        and stats.get("MP") == {"base": 6, "per_level": 0.0}
        and stats.get("HP") == {"base": 20, "per_level": 0.0}
    )


def _bovis_miauz(room, roster, native):
    # Native 3842 has AP and MP but no spell book. Only the original trio in
    # the third pillar room is entitled to this passive combat target.
    stats = native.get("statistics", {})
    return (
        room.get("order") == 3
        and room.get("passive_targets") == [3842]
        and room.get("native_inert_combat_targets") == [3842]
        and room.get("encounter_scene", {}).get("policy_id")
        == "wakemu.bovis-room3-native-pillars.v1"
        and [
            (row.get("reference", row.get("ref_id")), row.get("count"), row.get("role"))
            for row in roster
        ]
        == [(3840, 1, "monster"), (3841, 1, "monster"), (3842, 1, "monster")]
        and native.get("ref") == 3842
        and native.get("min_level") == native.get("max_level") == 26
        and not native["native_abilities"]
        and stats.get("AP") == {"base": 5, "per_level": 0.0}
        and stats.get("MP") == {"base": 6, "per_level": 0.0}
        and stats.get("HP") == {"base": 600, "per_level": 0.0}
    )


def _bovis_miauz_admission(configuration, selected, order, native):
    topology = configuration["topology"]
    room = next((row for row in topology["rooms"] if row["order"] == order), {})
    plan = configuration.get("compiled_plan", {})
    roster = next(
        (row["monsters"] for row in plan.get("rooms", ()) if row["order"] == order), ()
    )
    return (
        configuration.get("version") == 2
        and configuration.get("slug") == "bovis-lair-1002"
        and configuration.get("route", {}).get("key") == "quest-map-1002-25510-2260"
        and topology.get("asset_map_id") == 1002
        and selected is not None
        and selected["id"] == "bovis-lair-1002"
        and selected["map_id"] == 1002
        and selected["maximum_members"] == 1
        and _bovis_miauz(room, roster, native)
    )


def _nileza_inert_admission(configuration, order, reference, native):
    from wakfu_server import owned_story_controller

    selected = owned_story_controller.policy(configuration)
    controller = configuration.get("topology", {}).get("owned_story_controller", {})
    room = next(
        (
            value
            for value in configuration.get("topology", {}).get("rooms", ())
            if value.get("order") == order
        ),
        {},
    )
    stats = native.get("statistics", {})
    return (
        configuration.get("slug") == "frigost-nileza-vault"
        and order == 1
        and selected is not None
        and selected["maximum_members"] == 1
        and configuration.get("topology", {}).get("asset_map_id") == 524
        and controller.get("id") == "frigost-nileza-vault"
        and controller.get("map_id") == 524
        and controller.get("admission", {}).get("quest_id") == 1190
        and room.get("passive_targets") == [2392]
        and room.get("native_inert_combat_targets") == [2392]
        and reference == 2392
        and native.get("ref") == 2392
        and native.get("min_level") == native.get("max_level") == 4
        and not native.get("native_abilities")
        and stats.get("AP") == {"base": 6, "per_level": 0.0}
        and stats.get("MP") == {"base": 6, "per_level": 0.0}
        and stats.get("HP") == {"base": 20, "per_level": 0.0}
    )


def passive_target_admission(configuration, order, reference, native):
    topology = configuration["topology"]
    targets = next(
        (
            row.get("passive_targets", ())
            for row in topology.get("rooms", ())
            if row["order"] == order
        ),
        (),
    )
    if reference not in targets:
        return False
    from wakfu_server import owned_story_controller

    selected = owned_story_controller.policy(configuration)
    if reference == 3842:
        if not _bovis_miauz_admission(configuration, selected, order, native):
            raise ValueError("Miauz requires the native Bovis room 3 trio")
        return True
    if (
        selected is None
        or selected["maximum_members"] != 1
        or not any(
            step["kind"] == "room_victory"
            and step["reference"] == order
            and any(effect["kind"] == "quest_objective" for effect in step["effects"])
            for step in selected["steps"]
        )
        or not passive_target(reference, native)
    ):
        if not _nileza_inert_admission(configuration, order, reference, native):
            raise ValueError("Passive story target lacks its native quest encounter")
    return True


def visible_bovis_groups(db, instance_id, groups):
    """Hide only the old pre-registered room 3 pair until Lua releases its actors."""
    hidden = db.execute(
        "SELECT s.group_id FROM dungeon_room_spawn_receipts s "
        "JOIN dungeon_instances i USING(instance_id) "
        "WHERE s.instance_id=%s AND s.room_order=3 AND s.asset_map_id=1002 "
        "AND i.context_route_key='quest-map-1002-25510-2260' "
        "AND NOT EXISTS (SELECT 1 FROM character_achievement_events e "
        "WHERE e.character_id=i.created_by_character_id AND e.event_key=%s)",
        (instance_id, f"owned-story:bovis-lair-1002:{instance_id}:{BOVIS_MIMI_INTRO}"),
    ).fetchone()
    if hidden is None:
        return groups
    return [row for row in groups if row["key"][2] != hidden["group_id"]]


def visible_horizon_groups(db, character, groups):
    """The scripted loss hands the original Voyager's role to Lua 2454/21277."""
    instance = character["instance_id"]
    owner = character["id"]
    hidden = db.execute(
        "SELECT s.group_id,e.payload FROM dungeon_room_spawn_receipts s "
        "JOIN dungeon_instances i USING(instance_id) "
        "JOIN character_achievement_events e ON e.character_id=i.created_by_character_id "
        "WHERE s.instance_id=%s AND s.room_order=1 AND s.asset_map_id=1295 "
        "AND i.context_route_key='quest-npc-1295-3405-654-5127-12282' "
        "AND i.created_by_character_id=%s AND e.event_key=%s",
        (
            instance,
            owner,
            f"owned-story:eliocalypse-4827-horizon:{instance}:horizon-defeat",
        ),
    ).fetchone()
    if hidden is None:
        return groups
    receipt = hidden["payload"]
    if (
        receipt.get("schema") != "owned-story-controller-v1"
        or receipt.get("step") != "horizon-defeat"
        or receipt.get("owner") != owner
        or receipt.get("instance_id") != instance
    ):
        return groups
    actors = receipt.get("evidence", {}).get("original_actor_ids")
    return [
        group
        for group in groups
        if not (
            tuple(group["key"]) == (1295, instance, hidden["group_id"])
            and len(group["members"]) == 1
            and group["members"][0]["ref"] == 5252
            and actors == [group["members"][0]["id"]]
        )
    ]


def can_spawn(db, groups, instance_id, configuration, room):
    """A later formation waits for real owned door/puzzle/scene receipts."""
    from wakfu_server import owned_story_controller

    selected = owned_story_controller.policy(configuration)
    if selected is None:
        return True
    required = room.get("requires")
    if (
        not isinstance(required, list)
        or any(not isinstance(step, str) or not step for step in required)
        or len(set(required)) != len(required)
        or not set(required) <= {step["id"] for step in selected["steps"]}
    ):
        raise ValueError("Owned story room has no reviewed spawn prerequisites")
    members = db.execute(
        "SELECT c.id,c.account_id FROM dungeon_instance_members m "
        "JOIN characters c ON c.id=m.character_id "
        "WHERE m.instance_id=%s AND m.status='active' ORDER BY c.id",
        (instance_id,),
    ).fetchall()
    if len(members) != 1:
        raise ValueError("Owned story spawn requires its one durable owner")
    member = members[0]
    character = groups.store.character(member["account_id"], member["id"], db)
    actual, completed = owned_story_controller._scope(db, groups.store, character)
    if owned_story_controller._digest(actual) != owned_story_controller._digest(
        selected
    ):
        raise ValueError("Owned story spawn differs from its pinned profile")
    # Native 2045/16296 creates Jemmy and Janes itself. Unlike room 1 it
    # neither receives nor hides the durable actors. Wait for scene cleanup.
    if (
        selected.get("id") == "bovis-lair-1002"
        and selected.get("map_id") == 1002
        and room.get("order") == 3
        and BOVIS_MIMI_INTRO not in completed
    ):
        return False
    if "resume_objectives" in selected and any(
        step["kind"] == "room_victory"
        and step["reference"] == room["order"]
        and step["id"] in completed
        for step in selected["steps"]
    ):
        return False
    return set(required) <= completed


def compile_rooms(document, *, geometry, exploration, monster):
    if (
        type(document) is not dict
        or document.get("schema") != SCHEMA
        or not document.get("id")
        or not document.get("provenance")
        or document.get("map_id") != geometry.map_id
        or exploration.get("map_id") != geometry.map_id
        or not exploration.get("topology_sha256")
        or not exploration.get("client_sha256")
        or not isinstance(document.get("rooms"), list)
        or not document["rooms"]
        or type(document.get("sequential_arenas", False)) is not bool
    ):
        raise ValueError("Story encounters lack reviewed native terrain")
    walking = {tuple(point) for point in exploration["cells"]}
    compiled, topology, seen = [], [], set()
    for expected_order, room in enumerate(document["rooms"], 1):
        if (
            type(room) is not dict
            or type(room.get("order")) is not int
            or room["order"] != expected_order
            or type(room.get("physical_room")) is not int
            or room["physical_room"] <= 0
            or not isinstance(room.get("requires"), list)
            or any(not isinstance(step, str) or not step for step in room["requires"])
            or not isinstance(room.get("bounds"), list)
            or len(room["bounds"]) != 4
            or any(type(value) is not int for value in room["bounds"])
            or type(room.get("z")) is not int
            or not isinstance(room.get("arena_seed"), list)
            or len(room["arena_seed"]) != 3
            or any(type(value) is not int for value in room["arena_seed"])
        ):
            raise ValueError("Story room requires explicit ordered arena bounds")
        left, bottom, right, top = room["bounds"]
        if left > right or bottom > top:
            raise ValueError("Story room has reversed arena bounds")
        altitudes = room.get("altitudes", [room["z"]])
        if (
            not isinstance(altitudes, list)
            or not altitudes
            or any(type(value) is not int for value in altitudes)
            or len(set(altitudes)) != len(altitudes)
            or room["z"] not in altitudes
        ):
            raise ValueError("Story room lacks explicit native altitude layers")
        available = {
            point
            for point in geometry.cells
            if left <= point[0] <= right
            and bottom <= point[1] <= top
            and point[2] in altitudes
        }
        seed = tuple(room["arena_seed"])
        if seed not in available:
            raise ValueError("Story arena anchor is outside native combat terrain")
        cells = reachable(seed, available, geometry.outgoing) & reachable(
            seed, available, geometry.incoming
        )
        if not cells <= walking or (
            cells & seen
            and (not document.get("sequential_arenas", False) or not room["requires"])
        ):
            raise ValueError(
                "Story arenas overlap without sequential authority or leave native walking terrain"
            )
        native_roster, references = [], set()
        targets = room.get("passive_targets", [])
        inert_targets = room.get("native_inert_combat_targets", [])
        if (
            not isinstance(targets, list)
            or any(type(identity) is not int or identity <= 0 for identity in targets)
            or len(set(targets)) != len(targets)
            or not isinstance(inert_targets, list)
            or any(
                type(identity) is not int or identity <= 0 for identity in inert_targets
            )
            or len(set(inert_targets)) != len(inert_targets)
            or not set(inert_targets) <= set(targets)
        ):
            raise ValueError("Passive story targets must name distinct native actors")
        if not isinstance(room.get("monsters"), list) or not room["monsters"]:
            raise ValueError("Story room has no explicit original formation")
        active_defender = False
        for entry in room["monsters"]:
            if (
                type(entry) is not dict
                or set(entry)
                not in ({"reference", "count"}, {"reference", "count", "role"})
                or entry.get("role", "monster") not in ("monster", "boss")
                or type(entry["reference"]) is not int
                or entry["reference"] <= 0
                or entry["reference"] in references
                or type(entry["count"]) is not int
                or not 1 <= entry["count"] <= 8
            ):
                raise ValueError("Story species/count declaration is invalid")
            native = monster(entry["reference"])
            box_goal = room.get("encounter_scene", {}).get("box_goals")
            passive_box = (
                isinstance(box_goal, dict)
                and box_goal.get("box_reference") == entry["reference"]
                and len(box_goal.get("goals", ())) == entry["count"]
            )
            from wakfu_server.combat_scene_ball_goals import declared_actor

            passive_ball = declared_actor(
                room.get("encounter_scene"), entry["reference"], entry["count"], native
            )
            passive_goal = entry["reference"] in targets
            inert_target = entry["reference"] in inert_targets
            if inert_target:
                if not (
                    _nileza_inert_target(document, room, native)
                    or (
                        document.get("id") == "bovis-lair-1002-encounters"
                        and document.get("map_id") == 1002
                        and _bovis_miauz(room, room["monsters"], native)
                    )
                ):
                    raise ValueError("Unqualified native inert combat target")
            elif passive_goal and not passive_target(entry["reference"], native):
                raise ValueError("Passive story target differs from its native actor")
            active_defender = active_defender or (
                not passive_goal and bool(native["native_abilities"])
            )
            if (
                native["ref"] != entry["reference"]
                or (
                    not native["native_abilities"]
                    and not passive_box
                    and not passive_ball
                    and not passive_goal
                )
                or not 0 < native["min_level"] <= native["max_level"]
            ):
                raise ValueError("Story actor lacks its native combat definition")
            native_roster.append(
                dict(
                    name=native["name"],
                    ref_id=native["ref"],
                    count=entry["count"],
                    role=entry.get("role", "monster"),
                    native_min_level=native["min_level"],
                    native_max_level=native["max_level"],
                    guide_min_level=None,
                    guide_max_level=None,
                )
            )
            references.add(entry["reference"])
        if targets and (not set(targets) < references or not active_defender):
            raise ValueError("Passive story targets need an active native defender")
        if len(cells) < sum(row["count"] for row in native_roster) + 8:
            raise ValueError("Story arena has no safe ordinary placement capacity")
        compiled.append(
            dict(order=expected_order, monsters=native_roster, diagnostics=[])
        )
        topology.append(
            dict(
                order=expected_order,
                requires=list(room["requires"]),
                anchor=list(seed),
                cells=[list(point) for point in sorted(cells)],
                encounter_region=dict(
                    schema_version=1,
                    cells=[list(point) for point in sorted(cells)],
                    anchor=list(seed),
                    provenance=document["provenance"],
                ),
            )
        )
        if targets:
            topology[-1]["passive_targets"] = list(targets)
        if inert_targets:
            topology[-1]["native_inert_combat_targets"] = list(inert_targets)
        if room.get("encounter_scene") is not None:
            from copy import deepcopy
            from wakfu_server.combat_encounter_scene_policy import prepare_scene

            scene = room["encounter_scene"]
            prepare_scene(
                scene,
                room_cells=cells,
                scope=dict(
                    map_id=geometry.map_id,
                    instance_id=1,
                    group_id=1,
                    room_order=expected_order,
                    policy_version=1,
                    route_key="offline-owned-story-validation",
                    evidence_hashes={},
                ),
            )
            topology[-1]["encounter_scene"] = deepcopy(scene)
        seen.update(cells)
    return compiled, topology
