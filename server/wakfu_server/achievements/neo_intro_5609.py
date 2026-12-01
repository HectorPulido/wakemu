"""Neo-only authenticated interactions for the introductory native quest 5609."""

import struct

from wakfu_server.maps import dungeon_criteria

QUEST_ID = 5609
SHIP_OBJECTS = {
    527: (35491, (6, 89, 0)),
    1134: (35492, (-41, -9, 0)),
    1135: (35493, (-18, 44, -60)),
    1136: (35494, (7, -22, -50)),
    1137: (35495, (-28, -115, 40)),
}
# Exact reachable landing cells from the installed map graph. Two native
# markers are decoration positions above/inside blocked terrain, not walkable
# arrival tiles; their approach points are the closest adjacent graph cells.
SHIP_BOARD_APPROACHES = {
    527: (6, 89, 0),
    1134: (-41, -9, 0),
    1135: (-16, 44, -60),
    1136: (7, -22, -50),
    1137: (-28, -116, 40),
}
HQ_ENTRY = (1461, 35290, 4741, 1464, (0, -6, 0))
HQ_PUBLIC_RETURN = (1464, 35322, 4742, 1461, (-3, -3, -8))
HQ_ENTRY_WALK = ((-3, -3, -8), (-2, -3, -8))
HQ_REPLY = (1464, 35518, 0, 0, (4, -10, 0))
PROFILE = "neo-introduction-5609"
HQ_REPLY_TEXT = "I sign up with the Neo Raid. Count me in."
SHIP_OBJECT_POSITIONS = {
    map_id: SHIP_BOARD_APPROACHES[map_id]
    for map_id in SHIP_OBJECTS
    if map_id in (527, 1134, 1135, 1136)
}


def _has_graph_neighbor(position, edges):
    x, y, z = position
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in range(-2, 3):
                neighbor = (x + dx, y + dy, z + dz)
                if neighbor != position and (
                    (position, neighbor) in edges or (neighbor, position) in edges
                ):
                    return True
    return False


def ship_approach(map_id, scene_path):
    """Return the native 11563 endpoint only when movement enters its exact tile."""
    target = SHIP_OBJECT_POSITIONS.get(map_id)
    if target is None or not isinstance(scene_path, (list, tuple)):
        return None
    path = [tuple(cell.get(axis) for axis in "xyz") for cell in scene_path]
    if len(path) < 2 or target not in path[1:]:
        return None
    if not any(
        source != target and destination == target
        for source, destination in zip(path, path[1:])
    ):
        return None
    return target


def recognizes_hq_reply(character, body):
    if (
        not isinstance(character, dict)
        or (character.get("map_id"), character.get("instance_id", 0)) != (1464, 0)
        or not isinstance(body, bytes)
        or len(body) != 12
    ):
        return False
    try:
        identity, action, parameter = struct.unpack(">qHH", body)
    except struct.error:
        return False
    return (identity, action, parameter) == HQ_REPLY[1:4]


def ship_board_route(character, body):
    """Resolve the authored public ship passage into the ordinary HQ approach.

    The placed 1586 descriptors have no generic-teleporter records. Accept only
    their exact zero-action interaction from the public landing beside a ship;
    the caller commits this route through mission_transport.transition.
    """
    if (
        not isinstance(character, dict)
        or character.get("instance_id", 0) != 0
        or not isinstance(body, bytes)
        or len(body) != 12
    ):
        return None
    try:
        requested_object, action, parameter = struct.unpack(">qHH", body)
    except struct.error:
        return None
    entry = next(
        (
            (map_id, source_id, position)
            for map_id, (source_id, position) in SHIP_OBJECTS.items()
            if map_id == character.get("map_id") and source_id == requested_object
        ),
        None,
    )
    if entry is None or action != 0 or parameter != 0:
        return None
    map_id, source_id, marker_position = entry
    position = SHIP_BOARD_APPROACHES[map_id]
    if tuple(character.get(axis) for axis in ("x", "y", "z")) != position:
        return None
    from wakfu_server import world_static, owned_story_mechanics

    native = next(
        (row for row in world_static.objects(map_id) if row["id"] == source_id),
        None,
    )
    if (
        native is None
        or native["type"] != "GenericActivableInteractiveElement"
        or tuple(int(native[axis]) for axis in ("x", "y", "z")) != marker_position
        or owned_story_mechanics._native_descriptor_parameter(native) != "1586"
    ):
        return None
    return {
        "source_map": map_id,
        "interactive_element_id": source_id,
        "destination_id": HQ_PUBLIC_RETURN[2],
        "destination": {
            "map_id": HQ_PUBLIC_RETURN[3],
            "instance_id": 0,
            "x": HQ_PUBLIC_RETURN[4][0],
            "y": HQ_PUBLIC_RETURN[4][1],
            "z": HQ_PUBLIC_RETURN[4][2],
        },
        "direction": -1,
        "native_definition_id": None,
        "authored_neo_ship_passage": True,
        "source_position": dict(zip(("x", "y", "z"), position)),
    }


def authorize_ship_board(db, store, character, source, route):
    """Recheck the selected owner, quest stage and native landing under SQL lock."""
    if not route.get("authored_neo_ship_passage"):
        raise ValueError("Unknown Neo public passage")
    map_id = route.get("source_map")
    object_id = route.get("interactive_element_id")
    installed = SHIP_OBJECTS.get(map_id)
    if (
        installed is None
        or installed[0] != object_id
        or source.get("map_id") != map_id
        or source.get("instance_id", 0) != 0
        or source.get("id") != character.get("id")
        or source.get("account_id") != character.get("account_id")
        or tuple(source.get(axis) for axis in ("x", "y", "z"))
        != tuple(character.get(axis) for axis in ("x", "y", "z"))
        or character.get("level", 0) < 12
    ):
        raise ValueError("Board from the marked ship landing")
    if (
        tuple(character.get(axis) for axis in ("x", "y", "z"))
        != SHIP_BOARD_APPROACHES[map_id]
    ):
        raise ValueError("Use the marked ship's reachable boarding approach")
    allowed, _scoped = access(db, store, character)
    if not allowed:
        raise ValueError("This ship passage is not available to this character")
    from . import storage

    progress = storage.load_locked(db, character["id"])
    if QUEST_ID not in progress["completed"] and (
        QUEST_ID not in progress["running"] or 11563 not in progress["objectives"]
    ):
        raise ValueError("Visit a marked ship before boarding this passage")


def handle_ship_board(session):
    """Commit the exact owner-scoped ship click through normal public travel."""
    state, runtime = session.state, session.runtime
    route = ship_board_route(state.character, state.body)
    if route is None:
        return False
    if (
        not state.loaded
        or session.environment_blocked()
        or state.environment_ticket is not None
        or state.fight is not None
        or state.combat_session is not None
        or state.pending_combat_return is not None
        or session.active_private_session() is not None
    ):
        from wakfu_server.ecology_feedback import information

        runtime.send(
            state.connection,
            state.service,
            *information("Boarding is unavailable right now."),
        )
        return True
    from psycopg import Error as DatabaseError
    from psycopg_pool import PoolTimeout

    try:
        from wakfu_server import mission_transport

        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            saved, packets = mission_transport.transition(
                runtime.STORE,
                state.account_id,
                state.generation,
                state.character,
                route,
                native_zaap=False,
                authorize=authorize_ship_board,
            )
        session.publish_public_transport(route, saved, generic_route=True)
        if packets:
            session.publish_settled_quest_packets(packets)
        runtime.record(
            event="neo_intro_ship_boarded",
            actor_id=saved["id"],
            source_map=route["source_map"],
            source_id=route["interactive_element_id"],
            destination_map=saved["map_id"],
        )
    except (ValueError, DatabaseError, PoolTimeout) as error:
        from wakfu_server.ecology_feedback import information

        runtime.send(state.connection, state.service, *information(str(error)))
        runtime.record(
            event="neo_intro_ship_board_rejected",
            actor_id=state.character["id"],
            reason=str(error)
            if isinstance(error, ValueError)
            else type(error).__name__,
        )
    return True


def verified_sources():
    """Fail closed if the installed public sources differ from reviewed data."""
    from wakfu_server import world_static, owned_story_mechanics

    expected = [
        (map_id, object_id, position, "1586")
        for map_id, (object_id, position) in SHIP_OBJECTS.items()
    ]
    expected.append((HQ_REPLY[0], HQ_REPLY[1], HQ_REPLY[4], "null"))
    for map_id, object_id, position, descriptor in expected:
        source = next(
            (row for row in world_static.objects(map_id) if row["id"] == object_id),
            None,
        )
        if (
            source is None
            or source["type"] != "GenericActivableInteractiveElement"
            or tuple(int(source[axis]) for axis in ("x", "y", "z")) != position
            or owned_story_mechanics._native_descriptor_parameter(source) != descriptor
        ):
            raise ValueError("Installed Neo mission interaction source changed")
    from wakfu_server.combat_geometry import published_geometry

    for map_id, approach in SHIP_BOARD_APPROACHES.items():
        geometry = published_geometry(map_id)
        if approach not in geometry.cells or not _has_graph_neighbor(
            approach, geometry.edges
        ):
            raise ValueError("Installed Neo ship approach is not graph-reachable")
    hq_geometry = published_geometry(HQ_ENTRY[0])
    if (
        HQ_ENTRY_WALK[0] not in hq_geometry.cells
        or HQ_ENTRY_WALK[1] not in hq_geometry.cells
        or HQ_ENTRY_WALK not in hq_geometry.edges
    ):
        raise ValueError("Installed ship-to-HQ door walk changed")
    from wakfu_server import generic_transports

    route = generic_transports.source(HQ_ENTRY[0], HQ_ENTRY[1])
    if route is None or len(route["destinations"]) != 1:
        raise ValueError("Installed Neo HQ route is missing")
    target = route["destinations"][0]
    if (
        route["definition_id"] != 4445
        or tuple(int(route[axis]) for axis in ("x", "y", "z")) != HQ_ENTRY_WALK[1]
        or target["destination_id"] != HQ_ENTRY[2]
        or target["map_id"] != HQ_ENTRY[3]
        or tuple(target[axis] for axis in ("x", "y", "z")) != HQ_ENTRY[4]
    ):
        raise ValueError("Installed Neo HQ route changed")
    return_route = generic_transports.source(HQ_PUBLIC_RETURN[0], HQ_PUBLIC_RETURN[1])
    if return_route is None or len(return_route["destinations"]) != 1:
        raise ValueError("Installed Neo HQ public return route is missing")
    target = return_route["destinations"][0]
    if (
        return_route["definition_id"] != 4446
        or target["destination_id"] != HQ_PUBLIC_RETURN[2]
        or target["map_id"] != HQ_PUBLIC_RETURN[3]
        or tuple(target[axis] for axis in ("x", "y", "z")) != HQ_PUBLIC_RETURN[4]
        or target["criterion"]
        or not target["native_altitude_walkable"]
    ):
        raise ValueError("Installed Neo HQ public return route changed")
    return True


def access(db, store, character):
    """Return (allowed, scoped_override) for only this owner's native intro."""
    try:
        if dungeon_criteria.is_neo_server(store):
            return True, False
    except ValueError:
        # Ordinary travel must stay usable when the optional Neo mode record is
        # absent; the owner-scoped local policy below remains fail-closed.
        pass
    from . import neo_raid_scope, mission_toolkit

    scope = neo_raid_scope.for_owner(db, character)
    if scope is None:
        return False, False
    revision = mission_toolkit._revision(db)
    if scope.revision != revision:
        return False, False
    return True, True


def settle(db, store, character, *, token, kind, reference):
    """Settle the exact committed HQ route only in Neo mode."""
    if (
        kind != "neo_hq_entered"
        or reference != HQ_ENTRY[2]
        or not isinstance(character, dict)
        or character.get("map_id") != HQ_ENTRY[3]
        or character.get("instance_id", 0) != 0
    ):
        return []
    allowed, _scoped = access(db, store, character)
    if not allowed:
        return []
    from . import mission_toolkit

    return mission_toolkit.settle(
        db,
        store,
        character,
        token=token,
        kind=kind,
        reference=reference,
        only_profile=PROFILE,
    )


def handle_walk(session, scene_path):
    """Credit the selected owner after walking onto an exact public ship target."""
    state, runtime = session.state, session.runtime
    character = state.character
    map_id = character.get("map_id")
    if (
        character.get("instance_id", 0) != 0
        or session.environment_blocked()
        or ship_approach(map_id, scene_path) is None
    ):
        return
    from . import mission_toolkit
    from . import storage

    owner = character["id"]
    endpoint = ship_approach(map_id, scene_path)
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=owner,
        )
        with runtime.STORE.connection() as db:
            db.execute(
                "SELECT id FROM accounts WHERE id=%s FOR UPDATE", (state.account_id,)
            )
            runtime.STORE.lock_character(
                db, state.account_id, state.generation, owner, selected=True
            )
            actual = runtime.STORE.character(state.account_id, owner, db)
            allowed, _scoped = access(db, runtime.STORE, actual)
            if (
                not allowed
                or (actual["map_id"], actual.get("instance_id", 0)) != (map_id, 0)
                or tuple(actual[axis] for axis in "xyz") != endpoint
                or actual["level"] < 12
            ):
                return
            progress = storage.load_locked(db, owner)
            if QUEST_ID in progress["completed"] or 11563 in progress["objectives"]:
                return
            packets = mission_toolkit.settle(
                db,
                runtime.STORE,
                actual,
                token=f"neo-5609-ship:{map_id}",
                kind="world_walk_checkpoint",
                reference=11563,
                only_profile=PROFILE,
            )
    if packets:
        session.publish_settled_quest_packets(packets)


def hq_reply(store, account_id, generation, character, body, *, loaded, blocked):
    """Apply the locally authored owner interaction using the standard receipt."""
    if not recognizes_hq_reply(character, body):
        return None
    from . import interactive_missions

    result = interactive_missions.interact(
        store,
        account_id,
        generation,
        character,
        body,
        loaded=loaded,
        blocked=blocked,
    )
    if result.get("applied"):
        from wakfu_server.ecology_feedback import information

        result["packets"].append(information(HQ_REPLY_TEXT))
    return result
