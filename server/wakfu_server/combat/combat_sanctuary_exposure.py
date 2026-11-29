"""Use the opposing START participant in Minibulia's two exposure listeners."""

from dataclasses import replace

EXPOSURE_STATES = {217198: 4602, 188141: 4603}
SHELL_LEAVES = {
    233074: (321, (4599.0, 0.0)),
    270399: (304, (4614.0, 0.0, 1.0, 0.0, -1.0, 0.0)),
}


def permits_sanctuary_shell_population(dispatcher, effect, invocation):
    """Apply the shell's whole-board leaves after actual glyph contact."""
    rule = SHELL_LEAVES.get(invocation.reference)
    if rule is None or dispatcher._active_ancestors != (233073, invocation.reference):
        return False
    fight = dispatcher.native_retention.fight
    roles = getattr(fight, "native_encounter_roles", None) or {}
    container = invocation.native_retained_container or {}
    if (
        fight.phase != "active"
        or roles.get("map_id") != 1132
        or container.get("type") != 3
        or container.get("native_kind") != "effect_area"
        or not invocation.wakemu_fresh_child_selection
        or not invocation.native_explicit_target
        or invocation.native_preselected_target
    ):
        return False
    uid = container.get("id")
    # The same root can retire the shell before applying its final leaf.
    area = fight.native_effect_areas.get(uid) or getattr(
        fight, "native_retired_area_managers", {}
    ).get(uid)
    entrant = fight.actors.get(invocation.target_id)
    if (
        area is None
        or area.get("reference") != 1208
        or area.get("executing") is not True
        or entrant is None
        or entrant.hp <= 0
        or entrant.controlled is not True
        or tuple(area["cell"]) != entrant.position
    ):
        return False
    family, parameters = rule
    if (
        effect.get("effect_class") != family
        or effect.get("parameter_count") != len(parameters) // 2
        or tuple(effect.get("parameters", ())) != parameters
        or effect.get("criteria")
        != 'IsBreedId("target", 4211) or IsBreedId("target", 4220)'
        or effect.get("area_class") != "anA"
        or effect.get("native_target_selector") != {"class": "fcE", "mask": 1 << 47}
        or effect.get("children")
    ):
        raise ValueError("Native Sanctuary shell leaf descriptor changed")
    return True


def exposure_start_participant(fight, invocation):
    state_id = EXPOSURE_STATES.get(invocation.reference)
    context = invocation.native_turn_boundary_context
    roles = getattr(fight, "native_encounter_roles", None) or {}
    if (
        state_id is None
        or context is None
        or context["phase"] != "start"
        or invocation.native_trigger_context is not None
        or roles.get("map_id") != 1132
    ):
        return None
    dragon = fight.actors.get(invocation.target_id)
    registration = fight.native_summon_registrations.get(invocation.target_id)
    if (
        dragon is None
        or dragon.hp <= 0
        or registration is None
        or registration["authority"]["breed_id"] != 4211
        or not any(
            entry.reference == state_id
            and entry.uid == invocation.state_uid
            and invocation.reference in entry.effect_ids
            for entry in dragon.state_ledger.entries
        )
    ):
        return None

    from .combat_external_turn_recipient import qualified_boundary_actor

    participant = qualified_boundary_actor(fight, turn_context=context)
    if participant.team != dragon.team:
        return participant.id
    return None


def bind_exposure_start(fight, invocation, source, definition):
    if (
        source.channel != 61
        or source.manager_actor_id != invocation.target_id
        or source.event_ids != (1001,)
        or definition["event_caster_code"] != 5
        or definition["event_target_code"] != 2
    ):
        return invocation
    participant = exposure_start_participant(fight, invocation)
    return (
        invocation
        if participant is None
        else replace(invocation, caster_id=participant)
    )
