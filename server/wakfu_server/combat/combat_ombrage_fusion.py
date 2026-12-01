"""Resolve Shadofang's original Fusion target from the admitted encounter."""


def fusion_candidates(actors, boss_id):
    """Exclude previously consumed Shadows that still have retained PVs."""
    return tuple(
        actor
        for actor in actors
        if actor.hp > 0
        and actor.controlled is False
        and not getattr(actor, "pve_withdrawn", False)
        and (source := getattr(actor, "native_summon_source", None))
        and source.get("ref") == 4791
        and source.get("caster_id") == boss_id
    )


def permits_fusion_population(dispatcher, plan, effect, invocation):
    if (
        invocation.reference != 268624
        or plan.get("native_trigger_source_reference") != 268618
        or plan.get("spell_id") != 6590
        or tuple(plan.get("effect_ids", ())) != (268625,)
        or dispatcher._active_ancestors != (268625, 268624)
        or dispatcher._active_activation is not None
        or invocation.native_explicit_target is not True
        or invocation.wakemu_fresh_child_selection is not True
        or invocation.native_preselected_target is not False
        or invocation.native_trigger_context is not None
    ):
        return False
    fight = dispatcher.native_retention.fight
    roles = getattr(fight, "native_encounter_roles", None) or {}
    boss_id = invocation.caster_id
    if (
        fight.phase != "active"
        or getattr(fight, "native_active_spell_id", None) != 6590
        or roles.get("map_id") != 1229
        or tuple(roles.get("monster_references", ())) != (4770,)
        or invocation.target_id != boss_id
    ):
        return False
    boss = fight.actors.get(boss_id)
    receipt = getattr(fight, "native_npc_initialization_receipts", {}).get(boss_id, {})
    if (
        boss is None
        or fight.current is not boss
        or boss.controlled is not False
        or boss.hp <= 0
        or boss.team != roles.get("npc_team")
        or receipt.get("ref") != 4770
        or receipt.get("initialized") is not True
    ):
        return False
    if (
        effect.get("effect_class") != 330
        or effect.get("area_class") != "anA"
        or effect.get("area_native") != "empty"
        or effect.get("criteria") != 'IsBreedId("target", 4791)'
        or effect.get("native_target_selector") != {"class": "fcE", "mask": 0}
        or effect.get("parameter_count") != 0
        or effect.get("parameters") not in ([], ())
        or tuple(effect.get("children", ())) != (268626, 268627)
    ):
        raise ValueError("Native Shadofang Fusion population descriptor changed")
    return True
