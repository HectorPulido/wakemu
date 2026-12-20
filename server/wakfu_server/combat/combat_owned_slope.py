"""Direct player steps omitted by the shared Sm(3, 0, 2) arena export."""

from contextvars import ContextVar

_committed = ContextVar("committed_player_slope", default=None)


def _selected_floor(qi, columns, cell, height):
    """QI.X selects the actual floor index. VA.a checks vertical clearance."""
    x, y, z = cell
    mask = qi._mask(x, y)
    if mask is None or mask & 0x300:
        return None
    rows = columns.column(x, y) or ()
    index = mask & 63
    if index >= len(rows):
        return None
    floor = rows[index]
    if floor.z != z or floor.bld < 0 or floor.through:
        return None
    for above in rows[index + 1 :]:
        if above.z - above.thickness >= z + height:
            break
        if not above.through:
            return None
    return rows, index


def allows_player_slope(fight, actor, origin, target):
    """Check a missing cardinal edge after ownership and dynamic QI validation."""
    status = getattr(actor, "native_death_status", None)
    provenance = getattr(fight, "native_qi_surface_provenance", None)
    height, jump = actor.native_los_height, actor.native_jump_height
    if (
        not isinstance(status, dict)
        or status.get("actor_kind") != "bjo"
        or actor.physical_radius != 0
        or type(height) is not int
        or not 0 < height <= 127
        or type(jump) is not int
        or jump != 4
        or not 2 < abs(target[2] - origin[2]) <= jump
        or abs(target[0] - origin[0]) + abs(target[1] - origin[1]) != 1
        or origin not in fight.walkable
        or target not in fight.walkable
        or not isinstance(provenance, dict)
        or (
            fight.native_qi_slots is None
            and not hasattr(fight, "native_pointer_checkpoint")
        )
    ):
        return False

    from .combat_qi_snapshot import NativeQISnapshot
    from .combat_qi_surface_catalog import native_qi_surface_provenance
    from .combat_sn_path import NativeSnColumns, native_sm_transitions

    map_id = provenance.get("map_id")
    if provenance != native_qi_surface_provenance(map_id):
        return False
    columns = NativeSnColumns.from_published(map_id)
    if columns.source_sha256 != provenance["source_sha256"]:
        return False
    qi = NativeQISnapshot(fight.native_qi_snapshot)
    start = _selected_floor(qi, columns, origin, height)
    end = _selected_floor(qi, columns, target, height)
    if start is None or end is None:
        return False
    source, i = start
    destination, j = end
    # Standard byQ/Sp point movement excludes special jumps and restricted
    # directional transitions. Only a direct Sm transition can attest this step.
    a, b = source[i].blf, destination[j].blf
    if a & (8 | 128) or b & (8 | 512) or a & b & 64 or a & 512 and not b & 256:
        return False
    return j in native_sm_transitions(i, source, destination, height=height, jump=jump)


def slope_callback(callback, slopes):
    """Carry only the paid step into event 1005, including its private previews."""

    def deliver(fight, actor, origin, target):
        if (origin, target) not in slopes:
            return callback(fight, actor, origin, target)
        token = _committed.set((fight.id, fight.turn_id, actor.id, origin, target))
        try:
            return callback(fight, actor, origin, target)
        finally:
            _committed.reset(token)

    return deliver


def committed_slope(fight, actor, origin, target):
    step = _committed.get()
    return step is not None and step == (
        fight.id,
        fight.turn_id,
        actor.id,
        tuple(origin),
        tuple(target),
    )
