"""Bind Ombrage's original Sun programs to their player population."""

from .combat_event_replay import NativeExternalEvent
from .combat_external_turn_recipient import qualified_boundary_actor

_LISTENER = 266882
_TABLE_PATTERN_STATE = 5663
_TABLE_PATTERN_LISTENER = 266790
_QUORUM = 266884
_SUN_LEAVES = {
    266883: (
        (_LISTENER, 266883),
        304,
        1 << 44,
        (5672.0, 0.0, 1.0, 0.0, -1.0, 0.0),
        'IsOnSpecificEffectArea("target", 1349) && IsPlayer() && IsInPlay("target")',
    ),
    266885: (
        (_LISTENER, _QUORUM, 266885),
        304,
        0,
        (5673.0, 0.0, 1.0, 0.0, -1.0, 0.0),
        'IsPlayer("target") && IsInPlay("target") && !HasState(5713, "target")',
    ),
    266886: ((_LISTENER, 266886), 321, 0, (5672.0, 0.0), ""),
}
_SUPREME_SUN_LEAVES = {
    268092: ((268091, 268092), *_SUN_LEAVES[266883][1:]),
    268094: ((268091, 268093, 268094), *_SUN_LEAVES[266885][1:]),
    268095: ((268091, 268095), *_SUN_LEAVES[266886][1:]),
}
_SUPREME_SUN_SOURCES = {
    266683: ("start", 1001, (60, 61), (266683, 268740, 266977, 266905)),
    266902: ("end", 1002, (61,), (266902, 266904, 266905)),
}


def validate_sun_table_source():
    from . import native_catalog
    from .paths import DATA_ROOT

    definitions = DATA_ROOT / "combat-state-definitions.json"
    state = native_catalog.record(definitions, "states", _TABLE_PATTERN_STATE)
    effect = native_catalog.record(definitions, "effects", _TABLE_PATTERN_LISTENER)
    metadata = native_catalog.record(
        DATA_ROOT / "native-retained-effect-metadata.json",
        "effects",
        _TABLE_PATTERN_LISTENER,
    )
    if (
        not state
        or _TABLE_PATTERN_LISTENER not in state.get("effect_ids", ())
        or not effect
        or effect.get("children") != [266792, 266791]
        or effect.get("target_masks") != [None, None, None, None, None, [1003], None]
        or not metadata
        or metadata.get("subscription") is not True
        or metadata.get("event_global_subscription") is not True
        or metadata.get("event_reverse_subscription") is not False
        or metadata.get("owner_on_caster") is not False
        or metadata.get("event_caster_code") != 2
        or metadata.get("event_target_code") != 2
        or metadata.get("event_execution_count") != -1
    ):
        raise ValueError("Native Ombrage Sun table listener changed")


def sun_table_uids(fight, boss, snapshot):
    """Select the Phase II pattern listener retained by the actual boss."""
    states = boss.state_ledger.entries
    if not any(
        entry.reference == 5654 and entry.caster_id == entry.target_id == boss.id
        for entry in states
    ):
        return frozenset()
    carriers = {
        entry.uid
        for entry in states
        if entry.reference == _TABLE_PATTERN_STATE
        and entry.caster_id == entry.target_id == boss.id
        and _TABLE_PATTERN_LISTENER in entry.effect_ids
    }
    selected = frozenset(
        entry.uid
        for entry in snapshot
        if entry.manager_id == boss.id
        and entry.generic_effect == _TABLE_PATTERN_LISTENER
    )
    for uid in selected:
        invocation = fight.native_owned_group_effects.get(uid, {}).get("invocation", {})
        if (
            invocation.get("reference") != _TABLE_PATTERN_LISTENER
            or invocation.get("state_uid") not in carriers
            or invocation.get("caster_id") != boss.id
            or invocation.get("target_id") != boss.id
        ):
            raise ValueError("Ombrage Sun table listener lacks its native carrier")
    return selected


def permits_sun_end_population(dispatcher, effect, invocation):
    """Let exact Sun programs mark, illuminate and clear across native PVs."""
    rule = _SUN_LEAVES.get(invocation.reference)
    supreme = rule is None
    if supreme:
        rule = _SUPREME_SUN_LEAVES.get(invocation.reference)
    if rule is None:
        return False
    activation = dispatcher._active_activation
    if activation is None:
        return False
    parent, source, _, _ = activation
    if supreme:
        source_rule = _SUPREME_SUN_SOURCES.get(parent.reference)
        if source_rule is None or invocation.state_uid == parent.state_uid:
            return False
        phase, event, channels, prefix = source_rule
        carrier_state, carrier_effect = 5674, 266905
    else:
        if parent.reference != _LISTENER or invocation.state_uid != parent.state_uid:
            return False
        # The original listener is self-scoped and subscribes on channel 6.
        phase, event, channels, prefix = "end", 1002, (6,), ()
        carrier_state, carrier_effect = 5663, _LISTENER
    context = invocation.native_turn_boundary_context
    if (
        dispatcher._active_ancestors != (*prefix, *rule[0])
        or not isinstance(source, NativeExternalEvent)
        or source.event_ids != (event,)
        or source.channel not in channels
        or context is None
        or context is not source.turn_boundary_context
        or context.get("phase") != phase
        or invocation.native_trigger_context is not None
        or invocation.native_explicit_target is not True
        or invocation.wakemu_fresh_child_selection is not True
        or invocation.native_preselected_target is not False
    ):
        return False

    fight = dispatcher.native_retention.fight
    roles = getattr(fight, "native_encounter_roles", None) or {}
    boss_id = source.manager_actor_id
    if (
        roles.get("map_id") != 1229
        or tuple(roles.get("monster_references", ())) != (4770,)
        or (parent.reference != 266902 and context.get("actor_id") != boss_id)
        or (parent.caster_id, parent.target_id) != (boss_id, boss_id)
        or (invocation.caster_id, invocation.target_id) != (boss_id, boss_id)
    ):
        return False
    qualified_boundary_actor(fight, turn_context=context)
    boss = fight.actors.get(boss_id)
    receipt = getattr(fight, "native_npc_initialization_receipts", {}).get(boss_id, {})
    if (
        boss is None
        or boss.controlled is not False
        or boss.hp <= 0
        or boss.team != roles.get("npc_team")
        or receipt.get("ref") != 4770
        or receipt.get("initialized") is not True
        or not any(
            entry.uid == invocation.state_uid
            and entry.reference == carrier_state
            and entry.caster_id == boss_id
            and entry.target_id == boss_id
            and carrier_effect in entry.effect_ids
            for entry in boss.state_ledger.entries
        )
    ):
        return False
    if not supreme:
        retained = getattr(fight, "native_owned_group_effects", {}).get(
            parent.base_uid, {}
        )
        original = retained.get("invocation", {})
        if (
            original.get("reference") != _LISTENER
            or original.get("caster_id") != boss_id
            or original.get("target_id") != boss_id
            or original.get("state_uid") != parent.state_uid
        ):
            return False

    _, family, mask, parameters, criterion = rule
    if (
        effect.get("effect_class") != family
        or effect.get("parameter_count") != len(parameters) // 2
        or tuple(effect.get("parameters", ())) != parameters
        or effect.get("criteria") != criterion
        or effect.get("area_class") != "anA"
        or effect.get("area_native") != "empty"
        or effect.get("native_target_selector") != {"class": "fcE", "mask": mask}
        or effect.get("children")
    ):
        raise ValueError("Native Ombrage Sun leaf descriptor changed")
    return True
