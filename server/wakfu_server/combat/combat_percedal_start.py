"""Apply and attest the original Iop Whistle opening summon."""

from .combat_protocol_reconstruction import decode_packet
from .achievements import percedal_training as training


# Native eYk getters exported by ExportMonsterCellGroupMetadata.java.
_CELL_GROUPS = {
    254536: ("anE", (1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0)),
    254597: ("anH", (1, 0, 0, 0, 1, 0, 0, 0, 0, 0, 1, 0, 0, 0, 2, 0)),
}


def cell_group_metadata(reference):
    area_class, raw_parameters = _CELL_GROUPS[reference]
    return {
        "area_class": area_class,
        "criterion_present": True,
        "raw_parameters": raw_parameters,
    }


def install(dispatcher, admission, *, fight_model):
    """Install state5381 on the admitted owner in the unpublished Ready preview."""
    from .combat_definitions import state_profile
    from .combat_effect_dispatch import EffectInvocation
    from .combat_native_timing_context import native_time_payload
    from .combat_state_handler import StateCarrierContext

    fight = dispatcher.native_retention.fight
    if (
        type(admission) is not training.Admission
        or fight_model != training.FIGHT_MODEL
        or fight.native_fight_model != fight_model
        or fight.phase != "active"
        or fight.native_start_event_delivered
    ):
        raise ValueError("Percedal requires an admitted ordinary fight opening")
    owner = fight.actors.get(admission.whistle.character_id)
    if (
        owner is None
        or not owner.controlled
        or owner.owner_id != admission.whistle.account_id
        or any(
            entry.reference == training.WHISTLE_STATE
            for entry in owner.state_ledger.entries
        )
    ):
        raise ValueError("Percedal whistle escaped its activating owner")
    handler = dispatcher.native_state_handler
    profile = state_profile(handler.catalog, training.WHISTLE_STATE, 1)
    if (
        profile["duration"] != -1
        or profile["realtime_duration"] != -1000
        or profile["skip_turn_timer"] is not True
        or tuple(profile["effects"]) != (254585, 254535, 254599, 255030)
    ):
        raise ValueError("Percedal whistle state differs from its installed source")
    invocation = EffectInvocation(2226, 1, owner.id, owner.id, owner.position)
    duration = profile["realtime_duration"]
    context = StateCarrierContext(
        profile["duration"],
        duration,
        False,
        None,
        None,
        False,
        False,
        False,
        0,
        native_time_payload(realtime_remaining=duration),
    )
    if not dispatcher.native_retention.apply_state_reference(
        handler, invocation, training.WHISTLE_STATE, 1, carrier_context=context
    ):
        raise ValueError("Percedal whistle state could not initialize")


def witness(fight, admission):
    """Attest a native opening based on the actual family307 creation delivery."""
    if (
        type(admission) is not training.Admission
        or not fight.native_start_event_delivered
    ):
        return None
    owner = admission.whistle.character_id
    found = []
    for actor_id, delivery in getattr(
        fight, "native_summon_creation_deliveries", {}
    ).items():
        if delivery["opcode"] != 12613:
            continue
        packet = decode_packet(
            delivery["opcode"], bytes.fromhex(delivery["payload_hex"])
        )
        effect = packet["effect"]
        if (
            packet["fight"] == fight.id
            and packet["immediate"] is True
            and effect["family"] == 307
            and effect["definition"] in training.SUMMON_EFFECTS
            and effect["caster"] == owner
            and effect["value"] == training.COMPANION
        ):
            found.append(
                training.OpeningSummon(
                    fight.id,
                    owner,
                    actor_id,
                    training.OPENING_EVENT,
                    training.WHISTLE_STATE,
                    effect["definition"],
                )
            )
    if len(found) > 1:
        raise ValueError("Percedal whistle created multiple native allies")
    return found[0] if found else None
