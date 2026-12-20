"""Literal Re.bkT native interactive activation positions, without radius guesses."""

import struct


def decode(record):
    """Decode exact i32/i32/i16 members from the installed bEH content frame."""
    raw = bytes.fromhex(record["payload_hex"])
    identity = struct.pack(
        ">hiih", record["map_id"], int(record["x"]), int(record["y"]), int(record["z"])
    )
    starts = [index for index in range(len(raw)) if raw.startswith(identity, index)]
    if len(starts) != 1:
        raise ValueError("Native interactive map/position frame is not unique")
    start = starts[0]
    if len(raw) < start + 21:
        raise ValueError("Truncated native interactive content frame")
    count = struct.unpack_from(">h", raw, start + 19)[0]
    if not 0 <= count <= 4096 or len(raw) < start + 21 + count * 10 + 2:
        raise ValueError("Invalid native activation-position count")
    return [
        list(struct.unpack_from(">iih", raw, start + 21 + index * 10))
        for index in range(count)
    ]


def walkon_floor_matches(map_id, polygon, positions):
    """Resolve a stale trigger height only on a single native walking surface."""
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns
    from wakfu_server.native_interaction_approaches import native_approach_height

    columns = {(x, y) for x, y, _ in positions}
    for x, y, trigger_z in polygon:
        if (x, y) not in columns:
            continue
        surfaces = NativeSnColumns.from_published(map_id).column(x, y) or ()
        # Never redirect an authored floor onto a bridge, basement or gap.
        if len(surfaces) != 1 or surfaces[0].bld < 0:
            continue
        floor_z = native_approach_height(surfaces, trigger_z)
        if floor_z is None or not 0 < abs(floor_z - trigger_z) <= 4:
            continue
        floor = (x, y, floor_z)
        if floor not in positions:
            continue
        cells = published_geometry(map_id).cells
        if floor in cells and (x, y, trigger_z) not in cells:
            return True
    return False
