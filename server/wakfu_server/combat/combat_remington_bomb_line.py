"""Resolve Remington's directional bomb searches from the marked fighter."""


def line_origin(handler, invocation, entry):
    """Keep Remington as mark owner, but use the bomb's team and facing."""
    fight = handler.fight
    surface = getattr(fight, "native_qi_surface_provenance", None)
    if (
        not surface
        or surface.get("map_id") != 1250
        or invocation.reference not in (335232, 335234, 335236, 335238)
        or entry.reference != 7411
        or entry.effect_ids != tuple(range(334826, 334848, 3))
        or handler.native_actor_reference is None
    ):
        return entry.caster_id
    source = fight.actors.get(entry.caster_id)
    bomb = fight.actors.get(entry.target_id)
    if (
        source is None
        or bomb is None
        or source.team == bomb.team
        or handler.native_actor_reference(source) != 2018
        or not any(
            mark.reference in (7409, 7427) and mark.caster_id == source.id
            for mark in bomb.state_ledger.entries
        )
    ):
        return entry.caster_id
    # State 7436 turns the bomb four times. Its 7411 roots scan offsets
    # 1..8 for a marked ally and measure the distance to that second bomb.
    return bomb.id


def contact(dispatcher, row):
    """Trigger the original single-use glyph if it appears under its marker."""
    fight = dispatcher.native_retention.fight
    surface = getattr(fight, "native_qi_surface_provenance", None)
    if (
        not surface
        or surface.get("map_id") != 1250
        or row.get("reference") != 1734
        or row.get("effect_reference") not in range(334662, 334677, 2)
        or getattr(fight, "native_effect_areas", {}).get(row.get("uid")) is not row
    ):
        return ()
    bomb = fight.actors.get(row.get("owner_id"))
    if bomb is None:
        return ()
    from .combat_effect_area_geometry import contains_area_cell

    for mark in bomb.state_ledger.entries:
        if mark.reference not in (7409, 7427):
            continue
        source = fight.actors.get(mark.caster_id)
        if (
            source is not None
            and source.team != bomb.team
            and source.hp > 0
            and fight._in_play(source)
            and contains_area_cell(row, source.position)
            and dispatcher.native_state_handler.native_actor_reference(source) == 2018
        ):
            # His own START removes the line before ordinary turn-start area
            # callbacks. Allow the native 10006 subscription to consume it now.
            return dispatcher.native_area_events.event(
                10006, source.id, area_uid=row["uid"]
            )
    return ()
