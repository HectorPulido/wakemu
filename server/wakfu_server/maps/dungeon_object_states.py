"""Native dungeon teleporter visibility/usability from committed room progress.

Official 12344 vectors reveal a door, then enable it without changing its
approach mask. The partial fj field 2 state is compatible with both clients.
This module encodes state only; the caller authorizes the owned private run.
"""

import struct


def _integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError("Invalid native dungeon state integer")
    return value


def state_payload(*, visible, usable, state_id=1):
    """Encode the verified bEI/bEG field 2 with neutral auxiliary flags."""
    if type(visible) is not bool or type(usable) is not bool:
        raise ValueError("Native visibility and usability must be booleans")
    if usable and not visible:
        raise ValueError("A usable dungeon door must be visible")
    _integer(state_id, 0, 32767)
    # fj partial field header followed by state, visible, usable, four flags,
    # and an empty additional-action collection, as read by bEI/bEG field 2.
    return bytes.fromhex("01020000000602") + struct.pack(
        ">h6Bi", state_id, visible, usable, 0, 0, 0, 0, 0
    )


def physical_door_payload(*, opened):
    """Encode typed bBk state without overwriting its native collision flags.

    bEI decodes state first, then writes bk/bh from auxiliary flags. Closed
    Door state therefore requires both flags true in the same field payload.
    Teleporters and other interactive element types retain state_payload.
    """
    if type(opened) is not bool:
        raise ValueError("Native Door projection requires committed boolean state")
    closed = not opened
    return bytes.fromhex("01020000000602") + struct.pack(
        ">h6Bi", int(closed), closed, False, False, closed, closed, 0, 0
    )


def state_packet(source, *, map_id, instance_id, visible, usable, state_id=1):
    """Encode only a registered native Teleporter owned by this asset map."""
    from wakfu_server.generic_transports import source as native_source

    _integer(instance_id, 1, 9223372036854775807)
    _integer(map_id, 0, 32767)
    identity = _integer(source.get("id"), 1, 9223372036854775807)
    _integer(source.get("map_id"), 0, 32767)
    if source.get("map_id") != map_id or native_source(map_id, identity) is None:
        raise ValueError("Dungeon state object is outside the native asset map")
    payload = state_payload(visible=visible, usable=usable, state_id=state_id)
    return 12344, struct.pack(">qH", identity, len(payload)) + payload


def native_interactions_enabled(topology):
    """Local automatic progression does not authorize native teleport actions.

    The dispatcher must enforce this alongside visibility updates; packet state
    alone is not server-side transport authorization.
    """
    return topology.get("policy") != "local_accessible_anchor_policy"


def _requires_unique_room_cells(topology, map_id):
    """Only typed doorless stories can share a sequential encounter arena.

    This cell index authorizes room-to-room door destinations. A story with no
    such doors uses its pinned native exits/transfers instead; its compiler's
    real-victory prerequisites still have to attest every overlapping arena.
    """
    from wakfu_server import owned_story_controller

    if (
        topology.get("policy") != owned_story_controller.SCHEMA
        or topology.get("doors") != []
        or topology.get("optional_room_policy") is not None
    ):
        return True
    selected = owned_story_controller.policy(dict(topology=topology))
    if selected is None or selected["map_id"] != map_id:
        raise ValueError("Shared story arena lacks its typed native controller")
    steps = {step["id"] for step in selected["steps"]}
    if any(
        not isinstance(room.get("requires"), list) or not set(room["requires"]) <= steps
        for room in topology["rooms"]
    ):
        raise ValueError("Shared story arena lacks its declared prerequisites")
    from wakfu_server.owned_story_configuration import validate_sequential_arenas

    validate_sequential_arenas(selected, topology["rooms"])
    return False


def packets(topology, sources, *, map_id, instance_id, unlocked_room, completed=False):
    """Hydrate all reviewed routes, including reverse routes and exterior exits.

    unlocked_room is the committed progression frontier, not the member's
    current physical room. An exterior exit in room 1 stays available; a final
    room exit becomes available after the final victory. Other exterior exits
    are unsupported rather than silently opened.
    """
    if topology.get("policy") == "native_shared_arena_sequential_policy":
        from wakfu_server import dungeon_shared_arena

        return dungeon_shared_arena.packets(
            topology,
            map_id=map_id,
            instance_id=instance_id,
            unlocked_room=unlocked_room,
            completed=completed,
        )
    if type(completed) is not bool:
        raise ValueError("Invalid dungeon completion state")
    if topology.get("asset_map_id", map_id) != map_id:
        raise ValueError("Dungeon topology belongs to another native asset")
    rooms = tuple(topology["rooms"])
    count = len(rooms)
    from wakfu_server.dungeon_optional_rooms import main_room_orders

    terminal = main_room_orders(topology)[-1]
    _integer(unlocked_room, 1, terminal)
    if completed and unlocked_room != terminal:
        raise ValueError("Completed dungeon has an inconsistent room frontier")
    from wakfu_server.dungeon_optional_rooms import cell_rooms

    cells = (
        cell_rooms(topology, reject_ambiguous=True)
        if _requires_unique_room_cells(topology, map_id)
        else {}
    )
    for expected, room in enumerate(rooms, 1):
        if type(room["order"]) is not int or room["order"] != expected:
            raise ValueError("Dungeon room order is not contiguous")
    owned = {}
    for source in sources:
        if source["map_id"] != map_id or source["id"] in owned:
            raise ValueError("Conflicting dungeon native object ownership")
        owned[source["id"]] = source
    if not native_interactions_enabled(topology):
        if topology["doors"]:
            raise ValueError(
                "Automatic dungeon topology cannot claim reviewed native doors"
            )
        from wakfu_server.dungeon_side_detours import visible_sources

        enabled_sources = visible_sources(topology, unlocked_room, completed)
        return tuple(
            state_packet(
                owned[identity],
                map_id=map_id,
                instance_id=instance_id,
                visible=identity in enabled_sources,
                usable=identity in enabled_sources,
            )
            for identity in sorted(owned)
        )
    from wakfu_server import dungeon_exit, dungeon_native_flow

    disabled = dungeon_native_flow.disabled_source_ids(topology, sources)
    aliases = dungeon_exit.exit_alias_ids(topology)
    availability = {identity: False for identity in disabled}
    for door in topology["doors"]:
        source = owned.get(door["source_id"])
        if source is None:
            raise ValueError("Dungeon door has no owned native object")
        start, end = door["source_room"], door["destination_room"]
        _integer(start, 1, count)
        _integer(end, 1, count)
        dungeon_native_flow.validate_transport_binding(topology, door)
        position = tuple(source[axis] for axis in ("x", "y", "z"))
        from wakfu_server import dungeon_native_flow

        if dungeon_native_flow.object_room(topology, source) != start:
            raise ValueError("Dungeon door source disagrees with native terrain")
        destination = next(
            (
                row
                for row in source["destinations"]
                if row["destination_id"] == door["destination_id"]
            ),
            None,
        )
        if destination is None or destination["map_id"] != map_id:
            raise ValueError("Dungeon door route is not native")
        target = tuple(destination[axis] for axis in ("x", "y", "z"))
        if cells.get(target) != end:
            raise ValueError("Dungeon door destination disagrees with native terrain")
        enabled = max(start, end) <= unlocked_room
        if door.get("binding_kind") == "native_entry_transfer":
            # Literal free stairs remain available after the first encounter;
            # path selection and combat admission are separate authorities.
            from wakfu_server.dungeon_entry_paths import validate_transfer

            validate_transfer(topology, door)
            enabled = True
        if source["id"] in availability and availability[source["id"]] != enabled:
            raise ValueError("Native object has conflicting door states")
        availability[source["id"]] = enabled
    from wakfu_server import owned_quest_transfers

    # A paid owned-instance transfer is not a free exterior return. Its source
    # may be a nonwalkable portal center outside all room cells; classify its
    # declared native authority before the ordinary exterior heuristic.
    for identity in owned_quest_transfers.declared_sources(
        topology, owned.values(), map_id=map_id
    ):
        if identity in availability and availability[identity] != completed:
            raise ValueError("Owned transfer conflicts with native dungeon state")
        availability[identity] = completed
    from wakfu_server import owned_story_exits

    # Dispatch gives an exact owned transfer precedence over the same native
    # exit endpoint. Keep the transfer's completion gate in projection too.
    transfer_endpoints = {
        (row["source_id"], row["destination_id"])
        for row in topology.get("owned_quest_transfers", ())
    }
    exterior_sources = {
        row["source_id"]
        for row in topology.get("native_story_exits", ())
        if (row["source_id"], row["destination_id"]) not in transfer_endpoints
    }
    story_exits = owned_story_exits.declared_sources(
        topology, owned.values(), map_id=map_id
    )
    for identity in story_exits & exterior_sources:
        if identity in availability and availability[identity] is not True:
            raise ValueError("Native story exit conflicts with dungeon door state")
        availability[identity] = True
    if topology.get("branch_routes"):
        from wakfu_server import dungeon_branches

        branches = dungeon_branches.validate(topology)
        selected = topology.get("selected_branch")
        if selected is not None:
            if selected not in branches:
                raise ValueError(
                    "Native interactive state has an unknown selected branch"
                )
            for key, branch in branches.items():
                if key != selected:
                    for identity in branch["source_ids"]:
                        availability[identity] = False
    for source in owned.values():
        # The reviewed internal topology already selected its allowed route.
        # A native object may also advertise a mutually exclusive Neo-server
        # destination; it does not turn this door into an exterior exit.
        if source["id"] in availability:
            continue
        if source["id"] in aliases:
            binding = dungeon_exit.physical_exit_binding(
                topology,
                source,
                native_source=lambda _map_id, identity: owned.get(identity),
            )
            availability[source["id"]] = dungeon_native_flow.exit_available(
                topology, binding, completed=completed
            )
            continue
        exterior = [
            row
            for row in source["destinations"]
            if row["map_id"] != map_id and not row.get("criterion", "").strip()
        ]
        if not exterior:
            continue
        from wakfu_server import dungeon_native_flow

        order = dungeon_native_flow.object_room(topology, source)
        if order is None:
            from wakfu_server import owned_story_controller

            if topology.get("policy") == owned_story_controller.SCHEMA:
                selected = owned_story_controller.policy(dict(topology=topology))
                claimed = {
                    row["source_id"]
                    for key in ("doors", "physical_exit_objects", "native_story_exits")
                    for row in topology.get(key, ())
                }
                if selected is not None:
                    claimed.update(
                        row["source_id"]
                        for key in ("native_links", "native_transfers")
                        for row in selected.get(key, ())
                    )
                if (
                    selected is not None
                    and selected["map_id"] == map_id
                    and source["id"] not in claimed
                ):
                    # Shared assets retain unrelated native exit objects.
                    # They do not belong to this pinned story's room scope.
                    availability[source["id"]] = False
                    continue
        if order not in (1, count, terminal):
            witness = topology.get("completed_exit_witness", {})
            bindings = [
                b
                for b in topology.get("physical_exit_objects", ())
                if b["source_id"] == source["id"] and b["room_order"] == order
            ]
            if (
                len(bindings) != 1
                or witness.get("source_id") != source["id"]
                or witness.get("room_order") != order
            ):
                raise ValueError("Unsupported exterior exit in an intermediate room")
        binding = next(
            (
                row
                for row in topology.get("physical_exit_objects", ())
                if row["source_id"] == source["id"]
            ),
            None,
        )
        availability[source["id"]] = (
            dungeon_native_flow.exit_available(topology, binding, completed=completed)
            if binding is not None
            else order == 1 or completed
        )
    from wakfu_server.dungeon_optional_vote_geometry import unlocked_transports

    availability.update({identity: True for identity in unlocked_transports(topology)})
    from wakfu_server.achievements import red_eyes_passage

    if red_eyes_passage.configured(topology):
        availability[red_eyes_passage.SOURCE] = False
    return tuple(
        state_packet(
            owned[identity],
            map_id=map_id,
            instance_id=instance_id,
            visible=enabled,
            usable=enabled,
        )
        for identity, enabled in sorted(availability.items())
    )


def transition_packets(
    topology,
    sources,
    *,
    map_id,
    instance_id,
    previous_unlocked_room,
    unlocked_room,
    previous_completed=False,
    completed=False
):
    """Reveal newly unlocked native objects before enabling their actions.

    Reconnect hydration uses packets(); a committed victory uses this delta.
    Repeated receipt delivery produces no extra state changes when the caller
    supplies identical before/after progression state.
    """
    sources = tuple(sources)
    before = packets(
        topology,
        sources,
        map_id=map_id,
        instance_id=instance_id,
        unlocked_room=previous_unlocked_room,
        completed=previous_completed,
    )
    after = packets(
        topology,
        sources,
        map_id=map_id,
        instance_id=instance_id,
        unlocked_room=unlocked_room,
        completed=completed,
    )
    if unlocked_room < previous_unlocked_room or previous_completed and not completed:
        raise ValueError("Dungeon object state progression cannot move backward")
    old = {struct.unpack_from(">q", body)[0]: body for opcode, body in before}
    owned = {source["id"]: source for source in sources}
    result = []
    for opcode, body in after:
        identity = struct.unpack_from(">q", body)[0]
        if old.get(identity) == body:
            continue
        # Offsets 19/20 are visible/usable in the verified 12344 fixed vector.
        if not old[identity][19] and body[19] and body[20]:
            result.append(
                state_packet(
                    owned[identity],
                    map_id=map_id,
                    instance_id=instance_id,
                    visible=True,
                    usable=False,
                )
            )
        result.append((opcode, body))
    return tuple(result)
