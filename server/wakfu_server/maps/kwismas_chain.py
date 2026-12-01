"""Settle native Kwismas workshop and storeroom visits after committed travel."""

from hashlib import sha256

from wakfu_server import generic_transports, world_static
from wakfu_server.combat_geometry import published_geometry
from wakfu_server.maps import kwismas_opening


WORKSHOP_ENTRY = (472, 27425, 977)
WORKSHOP_OBJECTIVE = 1681
STOREROOM_ENTRY = (474, 17342, 981)
STOREROOM_OBJECTIVE = 3183
_EXPECTED_REWARDS = {
    837: ((1183, 6, False, (50000,), "aJP"),),
    1691: (
        (3014, 5, False, (15067, 1), "aJP"),
        (3015, 2, False, (119,), "aJP"),
        (2976, 6, False, (90000,), "aJP"),
    ),
}

_SOURCES = {
    (472, 27425): (
        "Teleporter",
        (6.0, -91.0, -80.0),
        "f01088e9814708778a184e9429cad70610fa6afd1c04b8625ad8f07f8c79e54e",
    ),
    (474, 17340): (
        "GenericActivableInteractiveElement",
        (-30.0, 1.0, 1.0),
        "5227ca5685a84687b8e7f46208756463a68d46baae72eda77645d42a59cae6eb",
    ),
    (474, 17342): (
        "Teleporter",
        (-30.0, 0.0, 2.0),
        "6b88610476c0594cfcd6fcc6f54209f0339c97f114982bf0246347c7556bc037",
    ),
}


def _object(map_id, identity):
    expected = _SOURCES[(map_id, identity)]
    row = next(
        (item for item in world_static.objects(map_id) if item["id"] == identity),
        None,
    )
    if (
        row is None
        or row["type"] != expected[0]
        or (row["x"], row["y"], row["z"]) != expected[1]
        or sha256(bytes.fromhex(row["payload_hex"])).hexdigest() != expected[2]
    ):
        raise ValueError("Kwismas native source differs from its installed object")
    return row


def _descriptor(source):
    payload = bytes.fromhex(source["payload_hex"])
    if len(payload) < 38:
        return None
    size = int.from_bytes(payload[33:37], "big", signed=True)
    if size != 2 or payload[37 : 37 + size] != b"49":
        return None
    return 49


def _native_destination(map_id, object_id, destination_id):
    source = _object(map_id, object_id)
    transport = generic_transports.source(map_id, object_id)
    if transport is None:
        raise ValueError("Kwismas native transport is absent")
    target = next(
        (
            item
            for item in transport["destinations"]
            if item["destination_id"] == destination_id
        ),
        None,
    )
    if target is None:
        raise ValueError("Kwismas native destination is absent")
    return source, transport, target


def validate_native_sources():
    """Pin the journal sources, original entry criterion and walkable floors."""
    _, workshop, workshop_target = _native_destination(*WORKSHOP_ENTRY)
    _, storeroom, storeroom_target = _native_destination(*STOREROOM_ENTRY)
    marker = _object(474, 17340)
    if (
        workshop["definition_id"] != 869
        or workshop_target["criterion"] != "IsAchievementComplete(836)"
        or workshop_target["cyZ"] != 122
        or workshop["approach_positions"] != [{"x": 6, "y": -90, "z": -80}]
        or (
            workshop_target["map_id"],
            workshop_target["x"],
            workshop_target["y"],
            workshop_target["z"],
            workshop_target["destination_id"],
        )
        != (474, -5, 8, 0, 977)
        or storeroom["definition_id"] != 872
        or storeroom_target["criterion"]
        or storeroom_target["cyZ"] != -1
        or (
            storeroom_target["map_id"],
            storeroom_target["x"],
            storeroom_target["y"],
            storeroom_target["z"],
            storeroom_target["destination_id"],
        )
        != (474, -34, -110, 8, 981)
        or _descriptor(marker) != 49
        or abs(marker["x"] - storeroom["x"])
        + abs(marker["y"] - storeroom["y"])
        + abs(marker["z"] - storeroom["z"])
        != 2
    ):
        raise ValueError("Kwismas native quest route changed")
    if any(
        (target["x"], target["y"], target["z"])
        not in published_geometry(target["map_id"]).cells
        for target in (workshop_target, storeroom_target)
        if target["native_altitude_walkable"]
    ):
        raise ValueError("Kwismas native destination no longer has walkable floor")


def _definitions(db, identity):
    rows = kwismas_opening._definitions(db, identity)
    row = rows[identity]
    actual_rewards = tuple(
        (
            reward.get("d"),
            reward.get("aeV"),
            reward.get("ckk"),
            tuple(reward.get("ckl", ())),
            reward.get("native_class"),
        )
        for reward in row.get("cjK", ())
    )
    if actual_rewards != _EXPECTED_REWARDS[identity]:
        raise ValueError("Kwismas native reward definition changed")
    return row


def settle_workshop_admission(db, store, character, generation):
    """Credit 837 only from the authenticated retained-dungeon entry receipt."""
    if character.get("map_id") != 474 or not character.get("instance_id"):
        return []
    from wakfu_server import dungeon_runtime

    instance_id = character["instance_id"]
    run, config = dungeon_runtime.configuration_for_instance(db, instance_id)
    if (
        run.get("context_route_key") != "legacy-map-474-27425-977"
        or run.get("context_policy_version") != 4
        or config.get("route", {}).get("key") != "legacy-map-474-27425-977"
        or config.get("version") != 4
        or config.get("route", {}).get("entry_map_id") != 472
        or config.get("route", {}).get("entry_object_id") != 27425
        or config.get("route", {}).get("destination_id") != 977
        or config.get("route", {}).get("native_template_id") != 122
        or run.get("entry_map_id") != 472
        or run.get("entry_object_id") != 27425
        or run.get("entry_destination_id") != 977
        or run.get("definition_id") != 1000474
        or run.get("start_map_id") != 474
        or config.get("topology", {}).get("policy") != "local_accessible_anchor_policy"
    ):
        return []
    receipt = db.execute(
        "SELECT o.event_id,o.source_x,o.source_y,o.source_z,o.destination_x,"
        "o.destination_y,o.destination_z FROM dungeon_transition_outbox o "
        "JOIN dungeon_instance_members m USING(instance_id,character_id) "
        "WHERE o.instance_id=%s AND o.character_id=%s AND o.session_generation=%s "
        "AND o.transition_kind='enter' AND o.source_instance_id=0 "
        "AND o.source_map_id=472 AND o.destination_map_id=474 "
        "AND o.destination_instance_id=%s AND m.status='active' "
        "ORDER BY o.event_id DESC LIMIT 1",
        (instance_id, character["id"], generation, instance_id),
    ).fetchone()
    if receipt is None or (
        receipt["source_x"],
        receipt["source_y"],
        receipt["source_z"],
    ) != (6, -90, -80):
        return []
    first = next(
        (room for room in config["topology"]["rooms"] if room["order"] == 1), None
    )
    if first is None or tuple(first["anchor"]) != (
        receipt["destination_x"],
        receipt["destination_y"],
        receipt["destination_z"],
    ):
        return []
    packets = _settle(
        db,
        store,
        character,
        837,
        1681,
        dict(
            event_id=receipt["event_id"],
            route_key="legacy-map-474-27425-977",
            policy_version=4,
            entry_map_id=472,
            entry_object_id=27425,
            destination_id=977,
            native_template_id=122,
        ),
    )
    now_ms = int(store.now().timestamp() * 1000)
    state = kwismas_opening.storage.load_locked(db, character["id"])
    completed_workshop = kwismas_opening.current_cycle_quest(
        db, store, character, state, now_ms, 837, completed=True
    )
    if completed_workshop is None:
        return packets
    storeroom = _definitions(db, 1691)
    from wakfu_server import dungeon_achievement_authority, dungeon_criteria

    if not dungeon_criteria.evaluate(
        store,
        storeroom["cjI"],
        character=character,
        queries=dungeon_achievement_authority.queries_from_state(state, now_ms=now_ms),
        now_ms=now_ms,
    ):
        return packets
    packets.extend(
        kwismas_opening._advance(
            db,
            store,
            character,
            storeroom,
            now_ms,
            source=dict(
                source_kind="kwismas_837_native_completion",
                completed_quest_id=837,
                route_key="legacy-map-474-27425-977",
                instance_id=instance_id,
                admission_event_id=receipt["event_id"],
            ),
        )
    )
    return packets


def _settle(db, store, character, quest_id, objective, source):
    now_ms = int(store.now().timestamp() * 1000)
    state = kwismas_opening.storage.load_locked(db, character["id"])
    definition = kwismas_opening.current_cycle_quest(
        db, store, character, state, now_ms, quest_id
    )
    if definition is None:
        return []
    _definitions(db, quest_id)
    return kwismas_opening._advance(
        db,
        store,
        character,
        definition,
        now_ms,
        source=source,
        objective=objective,
    )


def _room3_visit_matches(character, path, run, config, progress, member):
    target = (-34, -110, 8)
    if (
        character.get("map_id") != 474
        or not character.get("instance_id")
        or not path
        or tuple(path[-1].get(axis) for axis in ("x", "y", "z")) != target
        or run.get("context_route_key") != "legacy-map-474-27425-977"
        or run.get("context_policy_version") != 4
        or run.get("entry_map_id") != 472
        or run.get("entry_object_id") != 27425
        or run.get("entry_destination_id") != 977
        or run.get("definition_id") != 1000474
        or run.get("start_map_id") != 474
        or config.get("route", {}).get("key") != "legacy-map-474-27425-977"
        or config.get("version") != 4
        or config.get("route", {}).get("entry_object_id") != 27425
        or config.get("route", {}).get("destination_id") != 977
        or config.get("topology", {}).get("asset_map_id") != 474
        or progress is None
        or progress["current_room"] != 3
        or progress["status"] != "active"
        or member is None
    ):
        return False
    from wakfu_server import dungeon_runtime

    try:
        return (
            dungeon_runtime.room_for_position(config, 474, *target, current_room=3) == 3
        )
    except ValueError:
        return False


def visit_storeroom(session, path):
    """Credit the 1691 examination only at room 3 after real traversal."""
    state, runtime = session.state, session.runtime
    character = state.character
    if (
        character is None
        or character.get("map_id") != 474
        or not character.get("instance_id")
        or not path
        or tuple(path[-1].get(axis) for axis in ("x", "y", "z")) != (-34, -110, 8)
    ):
        return []
    target = (-34, -110, 8)
    from wakfu_server import dungeon_runtime
    from wakfu_server.paid_containers import _leased_owner

    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=character["id"],
        )
        with runtime.STORE.connection() as db:
            _leased_owner(
                runtime.STORE, db, state.account_id, state.generation, character
            )
            current = runtime.STORE.character(state.account_id, character["id"], db)
            if (
                current.get("instance_id") != character.get("instance_id")
                or current.get("map_id") != 474
                or tuple(current.get(axis) for axis in ("x", "y", "z")) != target
            ):
                return []
            run, config = dungeon_runtime.configuration_for_instance(
                db, current["instance_id"]
            )
            progress = db.execute(
                "SELECT current_room,status FROM dungeon_room_runs WHERE instance_id=%s",
                (current["instance_id"],),
            ).fetchone()
            member = db.execute(
                "SELECT 1 FROM dungeon_instance_members WHERE instance_id=%s "
                "AND character_id=%s AND status='active'",
                (current["instance_id"], current["id"]),
            ).fetchone()
            if not _room3_visit_matches(current, path, run, config, progress, member):
                return []
            if _descriptor(_object(474, 17340)) != 49:
                return []
            source, _, native_target = _native_destination(*STOREROOM_ENTRY)
            if (source["x"], source["y"], source["z"]) != (-30, 0, 2) or (
                native_target["x"],
                native_target["y"],
                native_target["z"],
            ) != target:
                raise ValueError("Kwismas storeroom source changed")
            return _settle(
                db,
                runtime.STORE,
                current,
                1691,
                3183,
                dict(
                    source_kind="kwismas_storeroom_examination",
                    instance_id=current["instance_id"],
                    room_order=3,
                    map_id=474,
                    position=dict(zip(("x", "y", "z"), target)),
                    native_source_object_id=17342,
                    native_destination_id=981,
                ),
            )
