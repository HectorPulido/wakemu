"""Reviewed actor-only native detours on automatic dungeon floors."""

import struct

from wakfu_server.dungeon_auto_edges import LOCAL_POLICY
from wakfu_server.dungeon_optional_rooms import main_room_orders


def bindings(topology):
    return topology.get("native_side_detours", {})


def visible_sources(topology, unlocked_room, completed):
    declaration = bindings(topology)
    if not declaration or completed or unlocked_room < declaration["minimum_room"]:
        return frozenset()
    return frozenset(row["source_id"] for row in declaration["transports"])


def _destination(native_source, map_id, binding):
    source = native_source(map_id, binding["source_id"])
    if source is None or source["definition_id"] != binding["source_definition_id"]:
        raise ValueError("Native detour source changed")
    matches = [
        row
        for row in source["destinations"]
        if row["destination_id"] == binding["destination_id"]
    ]
    if len(matches) != 1:
        raise ValueError("Missing or ambiguous native detour destination")
    destination = matches[0]
    approaches = [
        [point[axis] for axis in ("x", "y", "z")]
        for point in source.get("approach_positions", ())
    ]
    if source.get("approach_mask") == 0:
        # Native zero-mask objects authorize their raw XY path endpoint.
        approaches.append([source[axis] for axis in ("x", "y", "z")])
    if (
        source["map_id"] != map_id
        or destination["map_id"] != map_id
        or destination["cyZ"] >= 0
        or destination["cyX"] != 0
        or destination["cyW"] != 0
        or destination["item_reference"] != 0
        or destination["criterion"].strip()
        or not destination["native_altitude_walkable"]
        or [destination[axis] for axis in ("x", "y", "z")]
        != binding["destination_position"]
        or destination["direction"] != binding["direction"]
        or binding["source_approach"] not in approaches
    ):
        raise ValueError("Native detour does not match its free same-map binding")
    return source, destination


def validate(topology, *, native_source):
    if "native_side_detours" not in topology:
        return
    declaration = bindings(topology)
    if (
        type(declaration) is not dict
        or declaration.keys() != {"minimum_room", "transports"}
        or topology.get("policy") != LOCAL_POLICY
        or type(declaration["minimum_room"]) is not int
        or declaration["minimum_room"] not in main_room_orders(topology)
        or not isinstance(declaration["transports"], list)
        or not declaration["transports"]
    ):
        raise ValueError("Invalid automatic dungeon detour declaration")
    unique = set()
    for row in declaration["transports"]:
        if not isinstance(row, dict) or row.keys() != {
            "source_id",
            "source_definition_id",
            "destination_id",
            "source_approach",
            "destination_position",
            "direction",
        }:
            raise ValueError("Invalid native detour binding")
        if (
            any(
                type(row[key]) is not int or row[key] <= 0
                for key in ("source_id", "source_definition_id", "destination_id")
            )
            or row["source_id"] in unique
            or type(row["direction"]) is not int
            or not 0 <= row["direction"] <= 7
            or any(
                not isinstance(row[key], list)
                or len(row[key]) != 3
                or any(type(coord) is not int for coord in row[key])
                for key in ("source_approach", "destination_position")
            )
        ):
            raise ValueError("Invalid or duplicate native detour source")
        unique.add(row["source_id"])
        _destination(native_source, topology["asset_map_id"], row)


def resolve(topology, character, body, progress, *, source_allowed):
    from wakfu_server.generic_transports import source as native_source

    if len(body) != 17:
        raise ValueError("Invalid native detour request length")
    source_id, destination_id, flag, mode = struct.unpack(">qiBi", body)
    declaration = bindings(topology)
    binding = next(
        (
            row
            for row in declaration.get("transports", ())
            if row["source_id"] == source_id
        ),
        None,
    )
    if (
        binding is None
        or flag != 0
        or mode != 2
        or progress["status"] != "active"
        or progress["current_room"] < declaration["minimum_room"]
        or character["map_id"] != topology["asset_map_id"]
        or character["instance_id"] <= 0
        or character["selected_character_id"] != character["id"]
        or destination_id != binding["destination_id"]
        or [character[axis] for axis in ("x", "y", "z")] != binding["source_approach"]
    ):
        raise ValueError("Native detour requires its active room and selected owner")
    source, destination = _destination(native_source, character["map_id"], binding)
    if source_allowed(character, source) is not True:
        raise ValueError("Native detour source requires an authorized approach")
    return destination
