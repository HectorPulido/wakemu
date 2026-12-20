"""Native manual dungeon traversal shared by physical gates and teleports."""

from wakfu_server import dungeon_physical_doors

TELEPORT_POLICY = "native_teleport_victory_policy"
MIXED_POLICY = "native_mixed_victory_policy"


def validate_transport_binding(topology, binding):
    """Validate an explicit transport frontier, including reviewed hub returns.

    Nonadjacent travel is opt-in for mixed native flows. Its gate identifies
    the victory that first unlocks the higher endpoint, never the source room.
    Literal source/destination verification remains the caller's responsibility.
    """
    if binding.get("binding_kind") == "native_entry_transfer":
        from wakfu_server.dungeon_entry_paths import validate_transfer

        return validate_transfer(topology, binding)
    start, end = binding["source_room"], binding["destination_room"]
    orders = {room["order"] for room in topology["rooms"]}
    if (
        type(start) is not int
        or type(end) is not int
        or start not in orders
        or end not in orders
    ):
        raise ValueError("Native transport endpoints leave reviewed rooms")
    mixed = topology.get("policy") == MIXED_POLICY
    gate = binding.get("progression_gate_room")
    if "progression_gate_room" in binding and (
        not mixed
        or type(gate) is not int
        or start == end
        or gate != max(start, end) - 1
    ):
        raise ValueError("Native transport progression gate contradicts its endpoints")
    if start == end:
        if not mixed:
            raise ValueError(
                "Same-stage native transport requires a reviewed mixed flow"
            )
        return None
    if abs(start - end) > 1 and (not mixed or gate is None):
        raise ValueError(
            "Nonadjacent native transport requires an explicit progression gate"
        )
    return max(start, end) - 1


def disabled_source_ids(topology, sources):
    """Validate explicit local exclusions without hiding a reviewed main path."""
    records = topology.get("disabled_native_sources", ())
    if topology.get("protozetime_daily_trial") is not None:
        from wakfu_server import protozetime_daily_trial

        if records:
            raise ValueError("The daily factory uses its exact native exit exclusions")
        records = protozetime_daily_trial.native_source_exclusions(topology)
    if not records:
        return frozenset()
    if topology.get("policy") != MIXED_POLICY or not isinstance(records, list):
        raise ValueError("Native source exclusions require an explicit mixed policy")
    from wakfu_server.dungeon_runtime_config import canonical_hash

    owned = {s["id"]: s for s in sources if s["map_id"] == topology["asset_map_id"]}
    mandatory = {
        b["source_id"]
        for key in (
            "doors",
            "physical_doors",
            "physical_exit_objects",
            "owned_quest_transfers",
        )
        for b in topology.get(key, ())
    }
    disabled = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != {
            "source_id",
            "reason",
            "source_sha256",
        }:
            raise ValueError(
                "Native source exclusion lacks exact identity, reason and hash"
            )
        identity = record["source_id"]
        if (
            type(identity) is not int
            or identity <= 0
            or identity in disabled
            or identity in mandatory
            or identity not in owned
            or not isinstance(record["reason"], str)
            or not record["reason"].strip()
            or record["source_sha256"] != canonical_hash(owned[identity])
        ):
            raise ValueError(
                "Native source exclusion conflicts with its catalog or reviewed main path"
            )
        disabled.add(identity)
    from wakfu_server.dungeon_optional_vote_geometry import unlocked_transports

    return frozenset(disabled) - unlocked_transports(topology)


def enabled(topology):
    return (
        dungeon_physical_doors.enabled(topology)
        or topology.get("policy") == "native_shared_arena_sequential_policy"
        or topology.get("policy") in (TELEPORT_POLICY, MIXED_POLICY)
    )


def object_room(topology, source):
    """Resolve literal source approaches without inventing walkable center cells."""
    from wakfu_server.dungeon_optional_continuations import (
        object_room as continuation_room,
    )

    owned_room = continuation_room(topology, source)
    if owned_room is not None:
        return owned_room
    if topology.get("policy") == "native_shared_arena_sequential_policy":
        from wakfu_server import dungeon_shared_arena

        cells = dungeon_shared_arena.validate(topology)
        if source.get("map_id") != topology["asset_map_id"]:
            raise ValueError("Shared arena source belongs to another asset map")
        exits = topology["physical_exit_objects"]
        return 1 if source["id"] == exits[0]["source_id"] else None
    if topology.get("rotation_choice"):
        from wakfu_server import dungeon_rotation

        shared = dungeon_rotation.shared_entry_room(topology, source)
        if shared is not None:
            return shared
    if topology.get("main_completion") is not None:
        from wakfu_server.dungeon_main_completion import object_room as completion_room

        completed_owner = completion_room(topology, source)
        if completed_owner is not None:
            return completed_owner
    asset_map = topology.get("asset_map_id")
    if asset_map is not None and source.get("map_id") != asset_map:
        raise ValueError("Native interactive object belongs to another asset map")
    from wakfu_server.dungeon_optional_rooms import cell_rooms

    cells = cell_rooms(topology)
    center = tuple(source[k] for k in ("x", "y", "z"))
    center_room = cells.get(center)
    if topology.get("policy") not in (TELEPORT_POLICY, MIXED_POLICY):
        return center_room
    if asset_map is None:
        raise ValueError("Native teleport topology lacks an asset map")
    bindings = [b for b in topology.get("doors", ()) if b["source_id"] == source["id"]]
    bindings += [
        dict(b, source_room=b["room_order"])
        for b in topology.get("physical_exit_objects", ())
        if b["source_id"] == source["id"]
    ]
    if not bindings:
        return center_room
    rooms = {b["source_room"] for b in bindings}
    if len(rooms) != 1:
        raise ValueError("Native interactive object has ambiguous room bindings")
    room = next(iter(rooms))
    literal = {
        tuple(p[k] for k in ("x", "y", "z"))
        for p in source.get("approach_positions", ())
    }
    if source.get("approach_blocks_center") is False:
        literal.add(center)
    for binding in bindings:
        approaches = set(map(tuple, binding.get("native_approach_cells", ())))
        if (
            not approaches
            or not approaches.issubset(literal)
            or any(cells.get(p) != room for p in approaches)
        ):
            raise ValueError(
                "Native interactive room lacks verified literal approaches"
            )
        if (
            binding.get("source_position") is not None
            and tuple(binding["source_position"]) != center
        ):
            raise ValueError("Native interactive source position changed")
    if center_room is not None and center_room != room:
        raise ValueError("Native source center contradicts its approach room")
    return room


def _portal_approach_gates(topology):
    """Bind an unresolved Door only on the sole step into a paired portal.

    A gate can sit inside one room, so region separation alone misses it.
    The free reverse transfer must land on its actual native collision cell.
    Project onto a copy so existing runs retain their signed configuration.
    """
    candidates = [
        row
        for row in topology.get("unresolved_native_elements", ())
        if row.get("kind") == "physical_gate" and row.get("regions") == []
    ]
    if (
        not candidates
        or topology.get("branch_routes")
        or topology.get("entry_path_policy")
    ):
        return topology
    from wakfu_server import generic_transports, world_static
    from wakfu_server.dungeon_native_door_collision import native_blocking_cells
    from wakfu_server.dungeon_optional_rooms import cell_rooms, main_room_orders

    map_id = topology["asset_map_id"]
    rooms = cell_rooms(topology, reject_ambiguous=True)
    main = set(main_room_orders(topology))
    edges = topology["exploration_geometry"]["edges"]
    portals = {}
    for binding in topology["doors"]:
        start, end = binding["source_room"], binding["destination_room"]
        if start not in main or end not in main or abs(start - end) != 1:
            continue
        source = generic_transports.source(map_id, binding["source_id"])
        if not source or len(source["destinations"]) != 1:
            continue
        dest = source["destinations"][0]
        center = tuple(source[k] for k in "xyz")
        landing = tuple(dest[k] for k in "xyz")
        if (
            dest["map_id"] == map_id
            and dest["destination_id"] == binding["destination_id"]
            and not dest["criterion"].strip()
            and dest["cyZ"] < 0
            and not dest["cyX"]
            and not dest["cyW"]
            and dest["native_altitude_walkable"]
            and not source["approach_blocks_center"]
            and not source["approach_positions"]
            and tuple(binding["source_position"]) == center
            and tuple(binding["destination_position"]) == landing
            and list(map(tuple, binding["native_approach_cells"])) == [center]
            and rooms.get(center) == start
            and rooms.get(landing) == end
        ):
            portals.setdefault((start, end), []).append((center, landing))

    native = {
        row["id"]: row for row in world_static.objects(map_id) if row["type"] == "Door"
    }
    gates = list(topology["physical_doors"])
    for (start, end), forward in portals.items():
        reverse = portals.get((end, start), ())
        if start >= end or len(forward) != 1 or len(reverse) != 1:
            continue
        source, arrival = forward[0]
        back, stair = reverse[0]
        if {tuple(a) for a, b in edges if tuple(b) == source} != {stair}:
            continue
        if not any(tuple(a) == arrival and tuple(b) == back for a, b in edges):
            continue
        matches = []
        for row in candidates:
            identity = row["source_id"]
            obj = native.get(identity)
            if (
                obj
                and (obj["x"], obj["y"]) == stair[:2]
                and tuple(obj[k] for k in "xyz") == tuple(row["position"])
                and stair in native_blocking_cells(map_id, row["position"])
                and world_static.dynamic_state(map_id, identity)
                == bytes.fromhex("01020000000602000101010001010000000000")
            ):
                matches.append(row)
        if len(matches) == 1 and not any(
            gate["source_id"] == matches[0]["source_id"] for gate in gates
        ):
            gates.append(
                dict(
                    source_id=matches[0]["source_id"],
                    position=matches[0]["position"],
                    source_room=start,
                    destination_room=end,
                )
            )
    return dict(topology, physical_doors=gates)


def _trigger_gate_packets(topology, map_id, unlocked_room):
    """Clear each released native trigger once, including multi-cell zones."""
    gates = topology.get("position_trigger_gates")
    if not gates:
        return ()
    import struct
    from wakfu_server import (
        dungeon_object_states,
        native_interactive_activation,
        world_static,
    )
    from wakfu_server.dungeon_optional_rooms import cell_rooms, main_room_orders

    rooms = cell_rooms(topology, reject_ambiguous=True)
    main = main_room_orders(topology)
    objects = world_static._MAPS.get(map_id, {})
    # bDf reports WALKON from the approach while its own tile is solid.
    # Retain the native baseline until victory. Afterward, clear both
    # collision flags even on a late chunk replay or a reconnect.
    opened = dungeon_object_states.state_payload(
        state_id=0, visible=False, usable=False
    )
    destinations = {}
    zones = {}
    for gate in gates:
        identity = gate["source_id"]
        native = objects.get(identity)
        position = tuple(gate["position"])
        destination = gate["destination_room"]
        if (
            not native
            or native["type"] not in ("PositionTrigger", "ZoneTrigger")
            or gate["native_object_type"] != native["type"]
            or rooms.get(position) != destination
            or destination not in main
            or gate["source_room"] != destination - 1
            or gate["source_room"] not in main
            or destinations.setdefault(identity, destination) != destination
        ):
            raise ValueError("Dungeon trigger differs from its native room boundary")
        if native["type"] == "ZoneTrigger":
            # One state packet unlocks the entire zone. Require every literal
            # cell to belong to that same boundary before publishing it.
            zones.setdefault(identity, []).append(position)
        elif tuple(native[key] for key in ("x", "y", "z")) != position and list(
            position
        ) not in native_interactive_activation.decode(native):
            raise ValueError("Dungeon trigger differs from its native room boundary")
    for identity, positions in zones.items():
        cells = native_interactive_activation.decode(objects[identity])
        if sorted(positions) != sorted(map(tuple, cells)):
            raise ValueError("Dungeon trigger differs from its native room boundary")
    return tuple(
        (12344, struct.pack(">qH", identity, len(opened)) + opened)
        for identity, destination in destinations.items()
        if destination <= unlocked_room
    )


def _progress_packets(
    topology,
    *,
    map_id,
    instance_id,
    unlocked_room,
    completed=False,
    recipient_character_id=None
):
    if topology.get("policy") == "native_shared_arena_sequential_policy":
        from wakfu_server import dungeon_shared_arena

        return dungeon_shared_arena.packets(
            topology,
            map_id=map_id,
            instance_id=instance_id,
            unlocked_room=unlocked_room,
            completed=completed,
        )
    if dungeon_physical_doors.enabled(topology) and topology.get("rotation_choice"):
        from wakfu_server import dungeon_excavation_runtime

        return dungeon_excavation_runtime.flow_packets(
            topology,
            map_id=map_id,
            instance_id=instance_id,
            unlocked_room=unlocked_room,
            completed=completed,
            recipient_character_id=recipient_character_id,
        )
    if dungeon_physical_doors.enabled(topology):
        return dungeon_physical_doors.packets(
            topology,
            map_id=map_id,
            instance_id=instance_id,
            unlocked_room=unlocked_room,
            completed=completed,
        )
    if topology.get("policy") not in (TELEPORT_POLICY, MIXED_POLICY):
        raise ValueError("Dungeon has no supported native manual flow")
    from wakfu_server import dungeon_object_states, generic_transports

    transport_packets = dungeon_object_states.packets(
        topology,
        [s for s in generic_transports._CATALOG if s["map_id"] == map_id],
        map_id=map_id,
        instance_id=instance_id,
        unlocked_room=unlocked_room,
        completed=completed,
    )
    if topology.get("policy") != MIXED_POLICY:
        return transport_packets
    import struct

    topology = _portal_approach_gates(topology)
    gate_ids = {d["source_id"] for d in topology["physical_doors"]}
    from wakfu_server import dungeon_branches

    gate_packets = dungeon_physical_doors.packets(
        dict(topology, policy=dungeon_physical_doors.POLICY),
        map_id=map_id,
        instance_id=instance_id,
        unlocked_room=unlocked_room,
        completed=completed,
        blocked_source_ids=dungeon_branches.unselected_gate_ids(topology),
    )
    return (
        transport_packets
        + tuple(
            packet
            for packet in gate_packets
            if struct.unpack_from(">q", packet[1])[0] in gate_ids
        )
        + _trigger_gate_packets(topology, map_id, unlocked_room)
    )


def packets(
    topology,
    *,
    map_id,
    instance_id,
    unlocked_room,
    completed=False,
    recipient_character_id=None
):
    output = _progress_packets(
        topology,
        map_id=map_id,
        instance_id=instance_id,
        unlocked_room=unlocked_room,
        completed=completed,
        recipient_character_id=recipient_character_id,
    )
    if topology.get("main_completion") is None:
        return output
    from wakfu_server.dungeon_main_completion import packets as completion_packets

    return tuple(output) + completion_packets(topology, completed=completed)


def validate_movement(topology, request, *, unlocked_room, completed=False):
    if topology.get("policy") == "native_shared_arena_sequential_policy":
        from wakfu_server import dungeon_shared_arena

        cells = dungeon_shared_arena.validate(topology)
        dungeon_shared_arena.stage(topology, unlocked_room)
        from wakfu_server.dungeon_optional_continuations import extra_cells

        cells = cells | extra_cells(topology)
        from wakfu_server.spatial_native import get_spatial

        get_spatial().call(
            "navigation.allowed_cells",
            request=request,
            cells=sorted(cells),
            start_error="Shared arena movement starts outside reviewed cells",
            step_error="Shared arena movement leaves reviewed cells",
        )
    if not enabled(topology):
        raise ValueError("Dungeon has no supported native exploration policy")
    if topology.get("policy") in (TELEPORT_POLICY, MIXED_POLICY):
        from wakfu_server.dungeon_optional_rooms import cell_rooms

        cells = cell_rooms(topology)
        if topology.get("protozetime_daily_trial") is not None:
            from wakfu_server import protozetime_daily_trial

            trial_cells = protozetime_daily_trial.native_exploration_cells(topology)
            cells.update(dict.fromkeys(trial_cells, 1))
        if topology.get("entry_path_policy") is not None:
            from wakfu_server.dungeon_entry_paths import (
                foyer_cells,
                accessible_postboss_orders,
            )

            cells.update({position: 1 for position in foyer_cells(topology)})
            accessible = accessible_postboss_orders(topology)
            cells = {
                position: (1 if room in accessible else room)
                for position, room in cells.items()
            }
        if topology.get("policy") == MIXED_POLICY:
            from wakfu_server.dungeon_native_door_collision import native_blocking_cells

            topology = _portal_approach_gates(topology)
            cells.update(
                {
                    cell: g["destination_room"]
                    for g in topology["physical_doors"]
                    for cell in native_blocking_cells(
                        topology["asset_map_id"], g["position"]
                    )
                }
            )
            from wakfu_server import dungeon_branches

            allowed = dungeon_branches.allowed_cells(topology)
            if allowed is not None:
                cells = {
                    position: room
                    for position, room in cells.items()
                    if position in allowed
                }
        if topology.get("entry_path_policy") is not None:
            accessible = accessible_postboss_orders(topology)
            cells = {
                position: (1 if room in accessible else room)
                for position, room in cells.items()
            }
        from wakfu_server.dungeon_optional_vote_geometry import extra_cells

        side_cells = extra_cells(topology)
        allowed = {point for point, room in cells.items() if room <= unlocked_room}
        from wakfu_server.spatial_native import get_spatial

        get_spatial().call(
            "navigation.allowed_cells",
            request=request,
            cells=sorted(allowed | side_cells),
            start_error="Native exploration crosses a locked room",
            step_error="Native exploration crosses a locked room",
        )
    # Reuse the proven native edge validator; never alter combat geometry.
    return dungeon_physical_doors.validate_movement(
        dict(topology, policy=dungeon_physical_doors.POLICY),
        request,
        unlocked_room=unlocked_room,
        completed=completed,
        blocked_source_ids=(
            dungeon_branches.unselected_gate_ids(topology)
            if topology.get("policy") == MIXED_POLICY
            else ()
        ),
    )


def exit_available(topology, binding, *, completed):
    """Shared arena native exit opens only after the final encounter."""
    if binding is None:
        return False
    if topology.get("policy") == "native_shared_arena_sequential_policy":
        from wakfu_server import dungeon_shared_arena

        dungeon_shared_arena.validate(topology)
        return completed is True
    if topology.get("entry_path_policy") is not None:
        from wakfu_server.dungeon_entry_paths import entrance_room_orders

        if binding["room_order"] in entrance_room_orders(topology):
            return True
    return binding["room_order"] == 1 or completed is True
