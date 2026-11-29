"""Native fcr line-of-sight conditions over opposing IN_PLAY fighters."""


def _validate_affiliation(affiliation):
    if type(affiliation) is not int or not -128 <= affiliation <= 127:
        raise ValueError("Missing selected native LOS eHg.bcM authority")


def _opposing_fighters(fight, actor_authority, affiliation):
    from .combat_global_pv_collections import global_fighter_guards
    from .combat_native_actor_lookup import native_actor_population

    if not hasattr(fight, "native_global_pv_collections"):
        raise ValueError("Missing complete native enemy LOS fdt population")
    for enemy in native_actor_population(fight):
        metadata = actor_authority(fight, enemy)
        if metadata.targeting.get("is_eGj") is not True:
            raise ValueError("Missing actual enemy LOS eGj type")
        team = getattr(enemy, "native_fight_affiliation", enemy.team)
        if type(team) is not int or not -128 <= team <= 127:
            raise ValueError("Missing actual enemy LOS fdt affiliation")
        if team != affiliation and global_fighter_guards(fight, enemy.id)["baF"]:
            yield enemy


def _visible(fight, actor_authority, source_id, endpoint, target):
    from .combat_casting_los import native_casting_los

    try:
        return native_casting_los(fight, actor_authority, source_id, endpoint, target)
    finally:
        # Native fcr.a clears QI.biO even after its first accepted ray.
        fight.native_qi_visibility_ignored_slots = []


def enemy_condition_los(
    fight, actor_authority, *, affiliation, target_id, target_position
):
    """eMs: an opposing fighter sees the selected point."""
    if target_position is None:
        return False
    _validate_affiliation(affiliation)
    from .combat_native_actor_lookup import native_actor
    from .combat_state_managers import registered_area_pv

    selected = native_actor(fight, target_id)
    if selected is None:
        selected = registered_area_pv(fight, target_id)
    if selected is None:
        return False  # Actual eII.b returned null/non-eHg.
    return any(
        _visible(fight, actor_authority, enemy.id, target_position, selected)
        for enemy in _opposing_fighters(fight, actor_authority, affiliation)
    )


def _point_direction(origin, endpoint):
    """aBn.y chooses the dominant axis, favoring Y on a diagonal tie."""
    dx, dy = (
        ((end - start + (1 << 31)) % (1 << 32)) - (1 << 31)
        for start, end in zip(origin[:2], endpoint[:2])
    )
    if dx == dy == 0:
        return None
    # Math.abs(Integer.MIN_VALUE) leaves that signed value unchanged.
    magnitude_x = dx if dx == -(1 << 31) else abs(dx)
    magnitude_y = dy if dy == -(1 << 31) else abs(dy)
    if dy == 0 or (dx and magnitude_x > magnitude_y):
        return (1 if dx > 0 else -1, 0)
    return (0, 1 if dy > 0 else -1)


def enemy_condition_los_to(
    fight, actor_authority, *, caster_id, target_position, aligned
):
    """eMt: the caster sees an opposing fighter, optionally in the target's direction."""
    if type(aligned) is not bool:
        raise ValueError("Native outgoing enemy LOS requires a boolean direction flag")
    if target_position is None:
        return False
    from .combat_global_pv_collections import (
        global_fighter_guards,
        global_fighter_registered,
    )
    from .combat_obstacle_condition import footprint

    caster = fight.actors.get(caster_id)
    if (
        caster is None
        or not global_fighter_registered(fight, caster_id)
        or not global_fighter_guards(fight, caster_id)["baF"]
    ):
        # A retained effect can still name its former caster after death.
        return False
    affiliation = getattr(caster, "native_fight_affiliation", caster.team)
    _validate_affiliation(affiliation)
    direction = _point_direction(caster.position, target_position) if aligned else None
    for enemy in _opposing_fighters(fight, actor_authority, affiliation):
        for x, y in footprint(enemy.position, enemy.physical_radius):
            endpoint = (x, y, enemy.position[2])
            if (
                direction is not None
                and _point_direction(caster.position, endpoint) != direction
            ):
                continue
            if _visible(fight, actor_authority, caster_id, endpoint, enemy):
                return True
    return False
