"""Reviewed reachable approaches for native NPCs on inaccessible platforms.

The authoritative actor is unchanged. Each approach is keyed by the complete
native placement so it cannot silently migrate to another actor or scene.
"""

ANCHORS = {
    # Native dojo platform at z=3 borders the reachable floor at z=0. The
    # captured Airyna identity and scene are distinct from the approach cell.
    (-1706442046308339, 5460, 1388, 0, 0, -19, 3): (0, -18, 0),
    # Gnat's seasonal Astrub waypoint sits above a blocked strip. The
    # courtyard floor two tiles north has a two-way public approach.
    (-2251799893494016, 4016, 527, 0, -9, 3, 3): (-9, 1, 0),
    # These NPC centers are isolated in the native terrain. Each adjacent
    # approach is connected to the public walking floor at the same height.
    (-2251799934991108, 2358, 504, 0, 6, -8, 5): (5, -8, 5),
    (-1776810790485981, 4688, 527, 0, 11, 155, 0): (10, 155, 0),
    (-1706442046308330, 5459, 1385, 0, 20, 17, 1): (19, 17, 1),
    (-1706442046308322, 5461, 1385, 0, -17, -4, 17): (-17, -3, 17),
    (-1706442046308328, 5467, 1385, 0, 12, 32, 1): (11, 32, 1),
    (-1776810787923716, 3257, 895, 0, 0, -2, 0): (-1, -2, 0),
}


def interaction_anchor(row):
    key = tuple(
        row.get(name)
        for name in ("actor_id", "reference_id", "map_id", "instance_id", "x", "y", "z")
    )
    value = ANCHORS.get(key)
    return dict(zip(("x", "y", "z"), value)) if value is not None else None


_PHYSICAL_PLACEMENTS = {
    # Jenry's reconstructed marker is under boat 26910. Keep boarding clear.
    (-2251799934992048, 2805): (
        "72c7887427a67688390b0629bf45fd806214616348eb0ce19197407c5cfc2733",
        (-145, 119, 0),
    ),
    # Laura's original waypoint sits behind a tall foreground pillar on 1003.
    # Face the open sand two tiles away from Lebbocq, clear of the mural.
    (-2251799934992704, 3827): (
        "c553c547e8cca49fdab2545ed4f9a31c698eff4f25a4982095d0b18175fdda30",
        (-7, -1, -15),
    ),
    # The school arch hides Thomas at (59, -1). Keep the usual approach
    # at (58, -1) clear and place him one tile west on the open carpet.
    (-2251799934952785, 3917): (
        "0fe7592c14e40112d9a173713c78bcd67cc94bcae99d66c216e4498c1c4db3d3",
        (57, -1, 0),
    ),
    # The village gate hides Karlin behind its post. The open sand is
    # within speaking range of the paired arrival at (-4, 0, 0).
    (-2251799934854552, 4551): (
        "41e8531331eab1c902db182c755f49ab663c7b617fb2931b3c9dc6007b6889ba",
        (-4, -4, 0),
    ),
    # Rushu's audience marker is on the roof at z=58. Both palace visits
    # reach the open floor outside the arch from the east at z=-4.
    (-2251799934995763, 5763): (
        "7e58de88066b0b72dc1e7019a114bb7029ecfa16046239074fbb9ae4f0ea5d88",
        (-50, 8, -4),
    ),
}


def physical_placement(row):
    """Project an unobstructed position without changing signed quest evidence."""
    placement = _PHYSICAL_PLACEMENTS.get((row.get("actor_id"), row.get("reference_id")))
    if placement is None:
        return row
    from wakfu_server.achievements.conversation import placement_signature

    signature, (x, y, z) = placement
    if placement_signature(row) != signature:
        return row
    return dict(row, x=x, y=y, z=z)
