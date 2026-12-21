"""Short client presentation of an already committed ordinary NPC walk."""

import struct

from wakfu_server.combat_area_contracts import SUPPORTED_AREA_CONTRACTS
from wakfu_server.combat_carrying import carrying_relations
from wakfu_server.combat_movement_runtime import direction_after_path
from wakfu_server.combat_orientation import facing_response


_HEADER = struct.Struct(">iiiqBB")
_CELL = struct.Struct(">iih")


def _standard_tail(fight, actor):
    """Return whether arrival needs aUY.cbj, or None for an unsafe projection."""
    properties = getattr(actor, "native_fight_properties", None) or ()
    counts = getattr(actor, "native_fight_property_counts", None) or {}
    if any(key in properties or counts.get(key) for key in (5, 18)):
        return None
    if any(carrying_relations(fight, actor).values()):
        return None
    # Locked actors must obtain their facing through aUY.cbj, which also
    # refreshes the mover's AURA through buH.a / buE.aH.
    required = 51 in properties or bool(counts.get(51))
    areas = getattr(fight, "native_effect_areas", {})
    if not isinstance(areas, dict):
        return None
    for area in areas.values():
        if not isinstance(area, dict):
            return None
        contract = area.get("native_area_contract")
        if not isinstance(contract, str) or contract not in SUPPORTED_AREA_CONTRACTS:
            return None
        if contract == "faN":
            owner = area.get("owner_id")
            if type(owner) is not int or not owner:
                return None
            required |= owner == actor.id
    return required


def project_move(native, body: bytes, *, with_effects=False, require_arrival=False):
    """Project a standalone 13624 immediately before its existing 13420 fence."""
    original = ((13624, body),)
    if not isinstance(body, bytes):
        return original
    count, remainder = divmod(len(body) - _HEADER.size, _CELL.size)
    if remainder or not 2 <= count <= 6553:
        return original
    fight_id, action_id, parent, identity, direction, mode = _HEADER.unpack_from(body)
    if mode != 0 or parent != -1 or direction > 7 or not identity or action_id <= 0:
        return original
    fight = native.fight
    actor = fight.current
    if (
        fight.id != fight_id
        or getattr(native, "action_id", None)
        not in (action_id, action_id + int(with_effects))
        or actor is None
        or actor.id != identity
        or getattr(actor, "hp", 0) <= 0
        or getattr(actor, "direction", None) != direction
        or _CELL.unpack_from(body, len(body) - _CELL.size) != actor.position
    ):
        return original
    try:
        tail = _standard_tail(fight, actor)
        if tail is None:
            return original
        cells = _CELL.iter_unpack(memoryview(body)[_HEADER.size :])
        previous = next(cells)
        for cell in cells:
            if abs(cell[0] - previous[0]) + abs(cell[1] - previous[1]) != 1:
                return original
            penultimate, previous = previous, cell
        if direction_after_path(penultimate, (previous,), direction) != direction:
            return original
    except ValueError:
        # An unverified carry relationship or a non-walking edge requires
        # the original native presentation.
        return original

    # aVt places the actor at the last cell. A one-point STANDARD at that
    # same cell has zero edges (acS.a returns and aUY.cby costs zero), but
    # aUY.cbj still refreshes the aura and applies the committed facing.
    # Never feed this arrival marker back into gameplay or charge MP again.
    prefix = body[:21] + b"\x01" + body[_HEADER.size :]
    if tail or require_arrival:
        finish = (13624, body[: _HEADER.size] + body[-_CELL.size :])
    else:
        finish = facing_response(fight_id, action_id, identity, direction)
    return (
        (13624, prefix),
        (13420, struct.pack(">i", fight_id)),
        finish,
    )
