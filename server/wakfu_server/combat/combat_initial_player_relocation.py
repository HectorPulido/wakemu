"""Validate ordinary fight placement away from prospective native spawn slots."""

from .combat_geometry import coordinate, prepare_geometry, reachable
from .combat_placement_footprints import covered_cells


def _fixed_slots(arena, scene, cells, obstacles):
    """Rebuild the fixed constructor footprints used by full_room_encounter."""
    from .combat_actor_snapshot import native_actor_catalog
    from .combat_encounter_scene_policy import _verified
    from .combat_fixed_actor_placement import member_positions

    descriptor = _verified(scene)["descriptor"]
    if (
        descriptor.get("full_room_scope") is not True
        or scene["scope"]["map_id"] != arena["map_id"]
        or frozenset(map(coordinate, scene["room_cells"])) != cells
    ):
        raise ValueError("Fixed placement changed its admitted room")
    # Keep occurrence order, including identical breeds. Friendly helpers and
    # ordinary generated members do not reserve a fixed constructor slot.
    roster = arena.get("native_environment_participant_footprints")
    if (
        not isinstance(roster, dict)
        or roster.get("map_id") != arena["map_id"]
        or not isinstance(roster.get("actors"), list)
        or any(not isinstance(actor, dict) for actor in roster["actors"])
    ):
        raise ValueError("Fixed placement lacks an admitted actor roster")
    actors = roster["actors"]
    members = [actor for actor in actors if actor.get("reference") is not None]
    fixed = member_positions(
        descriptor,
        [dict(ref=actor["reference"]) for actor in members],
        room_cells=cells,
    )
    profiles = native_actor_catalog()["npc_profiles"]
    slots = set()
    for index, center in fixed.items():
        actor = members[index]
        radius = profiles.get(str(actor["reference"]), {}).get("physical_radius")
        if (
            type(radius) is not int
            or not 0 <= radius <= 127
            or type(actor.get("physical_radius")) is not int
            or actor["physical_radius"] != radius
            or coordinate(actor.get("position")) != center
        ):
            raise ValueError("Fixed placement differs from the admitted native actor")
        body = covered_cells(center, radius, cells)
        if body & (obstacles | slots):
            raise ValueError(
                "Fixed actor placement overlaps an initial native obstacle"
            )
        slots.update(body)
    return slots


def validated_destination(arena, *, original=None):
    record = arena.get("native_initial_player_relocation")
    pair = arena.get("participant_player_position")
    if (
        not isinstance(record, dict)
        or set(record) != {"schema", "physical_radius", "reserved_cells"}
        or record["schema"] != "wakemu-reserved-slot-placement-v1"
        or type(record["physical_radius"]) is not int
        or not 0 <= record["physical_radius"] <= 127
        or not isinstance(pair, (tuple, list))
        or len(pair) != 2
        or arena.get("native_encounter_scene_layout") is not None
    ):
        raise ValueError("Invalid reserved-slot player placement")
    source, destination = map(coordinate, pair)
    cells = frozenset(map(coordinate, arena["validated_cells"]))
    reserved = frozenset(map(coordinate, record["reserved_cells"]))
    if (
        source == destination
        or not reserved
        or not reserved <= cells
        or len(reserved) != len(record["reserved_cells"])
        or original is not None
        and source != tuple(original)
    ):
        raise ValueError(
            "Reserved-slot placement changed its world origin or native floor"
        )
    radius = record["physical_radius"]
    if (
        not covered_cells(source, radius, cells) & reserved
        or covered_cells(destination, radius, cells) & reserved
    ):
        raise ValueError("Reserved-slot placement does not clear its native footprint")
    from .combat_encounter_roles import roles_from_record

    roles = arena.get("native_encounter_roles")
    player_team = 0 if roles is None else roles_from_record(roles).player_team
    if destination not in set(map(coordinate, arena["placement_cells"][player_team])):
        raise ValueError("Reserved-slot player destination is outside placement")
    geometry = prepare_geometry(
        dict(map_id=arena["map_id"], cells=cells, edges=arena["valid_edges"])
    )
    if destination not in reachable(source, cells, geometry.outgoing):
        raise ValueError("Reserved-slot placement crosses disconnected native floors")
    scene = arena.get("native_encounter_scene")
    if scene is not None:
        from .combat_encounter_scene_policy import declared_spawn_cells
        from .combat_encounter_glyph_bootstrap import declared_environment_blockers

        descriptor = scene["descriptor"]
        expected = declared_spawn_cells(descriptor) | declared_environment_blockers(
            descriptor.get("native_initial_glyphs", ())
        )
        if descriptor.get("fixed_actor_placements"):
            expected |= _fixed_slots(arena, scene, cells, expected)
        if reserved != expected:
            raise ValueError("Reserved-slot placement changed admitted scene slots")
    return destination
