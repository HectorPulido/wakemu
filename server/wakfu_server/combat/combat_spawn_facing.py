"""Choose fresh NPC facing with the same cardinal sectors as ordinary casts."""


def fresh_npc_facing(monster, position, targets, *, actor=None):
    """Keep the ordinary constructor facing on rigs that forbid auto-turns."""
    from .combat_property_wire import ordinary_monster_property_counts

    # The first wave precedes snapshot installation. Reinforcements already
    # have live counters, so read those instead of reloading breed defaults.
    if ordinary_monster_property_counts(monster, actor).get(51):
        return 3
    return toward_nearest(position, targets)


def toward_nearest(position, targets, *, default=3):
    from .combat_cast_facing import cast_direction

    targets = [
        (identity, point)
        for identity, point in targets
        if tuple(point[:2]) != tuple(position[:2])
    ]
    if not targets:
        return default
    _, target = min(
        targets,
        key=lambda row: (
            abs(row[1][0] - position[0]) + abs(row[1][1] - position[1]),
            abs(row[1][2] - position[2]),
            row[0],
        ),
    )
    return cast_direction(
        target[0] - position[0], target[1] - position[1], diagonals=False
    )
