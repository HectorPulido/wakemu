"""Bind the Ancient Egg's original phase effect to its registered hatchling."""

from dataclasses import replace


def bind_hatch_phase(dispatcher, effect, invocation, ancestors):
    if invocation.reference != 217094 or ancestors != (217089,):
        return invocation
    activation = dispatcher._active_activation
    if activation is None:
        return invocation
    parent = activation[0]
    if (
        parent.reference != 217089
        or parent.state_uid is None
        or invocation.state_uid != parent.state_uid
        or invocation.caster_id != parent.caster_id
        or invocation.target_id != parent.target_id
        or invocation.native_explicit_target is not True
        or invocation.wakemu_fresh_child_selection is not True
    ):
        return invocation
    if (
        effect.get("effect_class") != 304
        or effect.get("area_class") != "anA"
        or effect.get("native_target_selector") != {"class": "fcE", "mask": 32}
        or tuple(effect.get("parameters", ())) != (4602, 0, 0, 1, -1, 0)
        or effect.get("criteria") != 'IsBreedId("target", 4211)'
        or effect.get("children")
    ):
        raise ValueError("Ancient Egg hatch phase descriptor changed")

    from .combat_core_reconstruction import decode_core_packet

    retention = dispatcher.native_retention
    fight = retention.fight
    egg = fight.actors.get(parent.caster_id)
    initial = getattr(fight, "native_npc_initialization_receipts", {}).get(
        parent.caster_id, {}
    )
    if egg is None or initial.get("ref") != 4400 or egg.hp != 0:
        return invocation

    # The birth packet is written only after the actual 307 registration.
    # Its action and producer distinguish this child from an earlier summon.
    deliveries = getattr(fight, "native_summon_creation_deliveries", {})
    hatchlings = []
    for identity, registration in fight.native_summon_registrations.items():
        if (
            registration["caster_id"] != egg.id
            or registration["authority"]["breed_id"] != 4211
        ):
            continue
        dragon = fight.actors.get(identity)
        delivery = deliveries.get(identity)
        if dragon is None or dragon.hp <= 0 or delivery is None:
            continue
        birth = decode_core_packet(
            delivery["opcode"], bytes.fromhex(delivery["payload_hex"])
        )
        if (
            birth["kind"] == "summon_birth"
            and birth["fight"] == fight.id
            and birth["action"] == retention.action_id
            and birth["effect"]["definition"] == 238804
            and birth["effect"]["cell"] == parent.cell
            and birth["summon"]["actor"] == identity
            and birth["summon"]["caster"] == egg.id
            and birth["summon"]["reference"] == 4211
            and birth["summon"]["team"] == egg.team == dragon.team
        ):
            hatchlings.append(dragon)
    if not hatchlings:
        return invocation
    if len(hatchlings) != 1:
        raise ValueError("Ancient Egg phase has multiple hatchlings")
    dragon = hatchlings[0]
    return replace(
        invocation,
        target_id=dragon.id,
        cell=tuple(dragon.position),
        native_preselected_target=True,
    )
