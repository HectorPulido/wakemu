"""Bind Samarilion's original global START listener to its registered summon."""

from .combat_encounter_owned_start_binding import _same_sequence


def samarilion_start_caster(fight, source, *, entry, original, definition, effect):
    from .combat_event_replay import NativeExternalEvent

    if (
        original.reference != 240522
        or not isinstance(source, NativeExternalEvent)
        or source.event_ids != (1001,)
        or source.channel != 61
        or source.turn_boundary_context is None
    ):
        return None
    if (
        effect.get("effect_class") != 330
        or effect.get("native_target_selector") != {"class": "fcE", "mask": 1}
        or not _same_sequence(effect.get("children"), [240521])
        or not _same_sequence(
            effect.get("target_masks"),
            [None, None, None, None, None, [1001, 1048], None],
        )
        or definition.get("subscription") is not True
        or definition.get("event_global_subscription") is not True
        or definition.get("event_reverse_subscription") is not False
        or definition.get("event_caster_code") != 2
        or definition.get("event_target_code") != 2
        or definition.get("event_execution_count") != 1
    ):
        return None

    from .combat_external_turn_recipient import qualified_boundary_actor

    qualified_boundary_actor(fight, turn_context=source.turn_boundary_context)
    summon_id = original.target_id
    if (
        source.manager_actor_id != summon_id
        or entry.manager_id != summon_id
        or entry.generic_effect != original.reference
    ):
        return None
    summon = fight.actors.get(summon_id)
    boss = fight.actors.get(original.caster_id)
    registration = getattr(fight, "native_summon_registrations", {}).get(summon_id, {})
    boss_receipt = getattr(fight, "native_npc_initialization_receipts", {}).get(
        original.caster_id, {}
    )
    if (
        summon is None
        or summon.hp <= 0
        or boss is None
        or boss.hp <= 0
        or boss.team != summon.team
        or boss_receipt.get("ref") != 4231
        or boss_receipt.get("initialized") is not True
        or not any(
            row.get("state_id") == 4665
            for row in boss_receipt.get("resolved_states", ())
        )
        or registration.get("actor_id") != summon_id
        or registration.get("caster_id") != boss.id
        or registration.get("authority", {}).get("breed_id") != 4228
        or (getattr(summon, "native_summon_source", None) or {}).get("ref") != 4228
    ):
        return None
    if not any(
        state.uid == original.state_uid
        and state.reference == 4661
        and state.target_id == summon_id
        and state.caster_id == boss.id
        and 240522 in state.effect_ids
        for state in summon.state_ledger.entries
    ):
        return None

    # The listener's global audience is independent of the current turn actor.
    # Its child selects an active ally with world property BOSS or ARCH. The
    # original summon manager must cast for that selector to include Samarilion.
    return summon_id
