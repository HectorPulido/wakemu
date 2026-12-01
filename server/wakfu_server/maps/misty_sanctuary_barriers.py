"""Project the original sanctuary doors from each committed opening window."""

from functools import lru_cache
import struct

from wakfu_server import misty_sanctuary_crucibles as crucibles
from wakfu_server.dungeon_object_states import physical_door_payload


# The installed cuts and one exact walkable cell on each side.
BARRIERS = {
    35125: (
        ((35110, 207, -175, 0), (35111, 208, -175, 0), (35112, 209, -175, 0)),
        (208, -184, 0),
        (204, -149, 0),
    ),
    35126: (
        ((35113, 5, 11, 53), (35114, 5, 12, 53), (35115, 5, 13, 53)),
        (0, 12, 53),
        (17, 7, 53),
    ),
    35127: (
        ((35122, 551, 552, 0), (35123, 551, 551, 0), (35124, 551, 550, 0)),
        (546, 551, 0),
        (570, 549, 0),
    ),
    35128: (
        ((35116, 298, 296, 0), (35117, 299, 296, 0), (35118, 300, 296, 0)),
        (299, 292, 0),
        (294, 322, 0),
    ),
    35129: (
        ((35119, 534, 59, 12), (35120, 535, 59, 12), (35121, 536, 59, 12)),
        (535, 51, 12),
        (532, 86, 12),
    ),
}
DOOR_IDS = frozenset(door[0] for doors, _, _ in BARRIERS.values() for door in doors)
DOOR_CELLS = frozenset(door[1:] for doors, _, _ in BARRIERS.values() for door in doors)


def _position(character):
    return character["x"], character["y"], character["z"]


def _public(character):
    return character is not None and (
        character["map_id"],
        character.get("instance_id", 0),
    ) == (crucibles.MAP_ID, 0)


@lru_cache(maxsize=len(BARRIERS))
def _interior(object_id):
    from wakfu_server.combat_geometry import published_geometry, reachable

    geometry = published_geometry(crucibles.MAP_ID)
    gates, entrance, outside = BARRIERS[object_id]
    cut = {tuple(door[1:]) for door in gates}
    if not {entrance, outside, *cut} <= geometry.cells:
        raise ValueError("Misty Isle sanctuary barrier lacks installed ground")
    edges = {
        cell: tuple(target for target in destinations if target not in cut)
        for cell, destinations in geometry.outgoing.items()
        if cell not in cut
    }
    inside = frozenset(reachable(entrance, geometry.cells - cut, edges))
    if outside in inside:
        raise ValueError("Misty Isle sanctuary barrier does not separate its chamber")
    return inside


def _openings(store, character):
    if not _public(character):
        return None
    from wakfu_server import misty_sanctuary_controller

    with store.connection() as db:
        if not misty_sanctuary_controller.enabled(db):
            return None
        rows = db.execute(
            "SELECT object_id, opened_at FROM misty_sanctuary_crucibles"
        ).fetchall()
    now = store.now()
    return {
        row["object_id"]
        for row in rows
        if row["opened_at"] is not None
        and now < row["opened_at"] + crucibles.OPEN_DURATION
    }


def _projections(store, character, object_ids):
    if not _public(character) or not object_ids:
        return
    relevant = {
        crucible: [gate for gate in gates if gate[0] in object_ids]
        for crucible, (gates, _, _) in BARRIERS.items()
    }
    if not any(relevant.values()):
        return
    opened = _openings(store, character)
    if opened is None:
        return
    current = _position(character)
    for crucible, gates in relevant.items():
        if not gates:
            continue
        # A player left inside when the opening expires can still walk out.
        retreat = current in _interior(crucible) or any(
            current == tuple(gate[1:]) for gate in BARRIERS[crucible][0]
        )
        payload = physical_door_payload(opened=crucible in opened or retreat)
        yield from ((gate[0], payload) for gate in gates)


def project(store, character, rows):
    """Apply to the normal world hydration/replay without a new map event."""
    ordered = {row["id"]: row for row in rows}
    for identity, payload in _projections(store, character, ordered):
        ordered[identity]["payload_hex"] = payload.hex()


def snapshots(store, character, object_ids):
    """Publish live door changes through the existing neighborhood state poll."""
    return (
        (12344, struct.pack(">qH", identity, len(payload)) + payload)
        for identity, payload in _projections(store, character, object_ids)
    )


def closed_cells(store, character, movement):
    """Override ordinary gate collisions while the sanctuary controls them."""
    opened = _openings(store, character)
    if opened is None:
        return None
    start = _position(movement["start_position"])
    blocked = []
    for crucible, (gates, _, _) in BARRIERS.items():
        if crucible in opened:
            continue
        cut = {tuple(gate[1:]) for gate in gates}
        inside = _interior(crucible)
        if start not in inside and start not in cut:
            blocked.extend(cut)
            continue
        outside = False
        cell = start
        for step in movement["steps"]:
            cell = tuple(
                cell[index] + step["d" + axis] for index, axis in enumerate("xyz")
            )
            if cell in cut or cell in inside:
                if outside or (start in cut and cell in inside):
                    raise ValueError("The Misty Isle sanctuary is closed")
            else:
                outside = True
    return blocked
