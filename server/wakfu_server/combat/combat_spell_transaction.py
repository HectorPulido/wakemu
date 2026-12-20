"""Common spell request -> ordered effects, with a single commit boundary.

Runtime factory must bind all handlers, queues and characteristic mutations to
preview only. No network emission is permitted before this function returns.
An eligible effect without a handler rejects the entire cast, including costs.
"""
from copy import deepcopy
from .combat_entry_executor import (
    entry_route,
    execute_entry_roots,
    private_entry_preview,
    seal_entry_transaction,
)
from dataclasses import dataclass
from .combat_cast import prepare_spell_cast
from .combat_effect_dispatch import EffectDispatcher, EffectInvocation
from .combat_spells import cast_animation, cast_notification
from .combat_geometry_snapshot import source_snapshot
from .combat_active_spell import active_spell_scope
from .combat_cast_facing import (
    begin_cast_facing,
    finish_mirrored_cast_facing,
)
from .combat_transaction_rng import transactional_spell_rng
from .combat_cast_events import cast_event_scope


@dataclass(frozen=True)
class SpellTransaction:
    fight: object
    plan: dict
    wp_remaining: int
    outcomes: tuple
    packets: tuple
    events: tuple
    source_state: dict
    action_id: int


@transactional_spell_rng
def prepare_spell_transaction(
    body,
    character,
    fight,
    owner_id,
    deck_blob,
    *,
    wp_current,
    action_id,
    line_of_sight,
    runtime_factory,
    conditional_context=None,
    critical=False,
):
    return _prepare_spell_transaction(
        body,
        character,
        fight,
        owner_id,
        deck_blob,
        wp_current=wp_current,
        action_id=action_id,
        line_of_sight=line_of_sight,
        runtime_factory=runtime_factory,
        conditional_context=conditional_context,
        critical=critical,
        plan_builder=prepare_spell_cast,
    )


@transactional_spell_rng
def _prepare_spell_transaction(
    body,
    character,
    fight,
    owner_id,
    deck_blob,
    *,
    wp_current,
    action_id,
    line_of_sight,
    runtime_factory,
    conditional_context=None,
    critical=False,
    plan_builder,
):
    """Validate and execute every native root on one authoritative preview.

    Factory(preview, plan) returns (dispatcher, packet_list). The list contains
    owned (opcode, payload) pairs and stays private until successful completion.
    Returning a transaction does not commit it to a session or send packets.
    """
    if type(wp_current) is not int or wp_current < 0:
        raise ValueError("Invalid authoritative WP")
    if type(action_id) is not int or not 0 < action_id < 1 << 31:
        raise ValueError("Invalid spell action ID")
    if type(critical) is not bool:
        raise ValueError("Missing explicit critical branch")
    from .combat_owned_native_spell_entry import owned_entry_preview
    from .combat_server_spell import _OWNED_PREPARE_SERVER_SPELL

    owned = (
        owned_entry_preview(
            fight,
            producer=_OWNED_PREPARE_SERVER_SPELL,
            factory=runtime_factory,
            action_id=action_id,
        )
        if plan_builder is _OWNED_PLAN_BUILDER
        else None
    )
    source_state, preview = (
        owned
        if owned is not None
        else private_entry_preview(fight, snapshot=source_snapshot, clone=deepcopy)
    )
    plan = plan_builder(
        body,
        character,
        preview,
        owner_id,
        deck_blob,
        wp=wp_current,
        line_of_sight=line_of_sight,
        conditional_context=conditional_context,
    )
    event_start = len(preview.events)
    caster = preview.actors[plan["actor_id"]]
    from .combat_normal_execution_origin import (
        normal_execution_origin,
    )

    if (
        caster.effect_stats is not None
        and 4 in caster.effect_stats
        and caster.effect_stats[4] != wp_current
    ):
        raise ValueError("WP snapshot disagrees with authoritative resource")
    wp_remaining = wp_current
    payment_done = False

    def pay_resources():
        nonlocal wp_remaining, payment_done
        if payment_done:
            raise ValueError("Owned spell resources were already paid")
        # Admission uses the original snapshot;1024 subscriptions may then
        # change live resources. Pay the admitted cost once from that balance.
        available_wp = (
            caster.effect_stats[4]
            if caster.effect_stats is not None and 4 in caster.effect_stats
            else wp_current
        )
        if (
            caster.ap < plan["costs"]["ap"]
            or caster.mp < plan["costs"]["mp"]
            or available_wp < plan["costs"]["wp"]
        ):
            raise ValueError("Spell resources changed before owned payment")
        from .combat_spell_resource_costs import pay_extra_resources, pay_spell_wp

        if caster.effect_stats is not None and 4 in caster.effect_stats:
            pay_spell_wp(preview, caster, plan["costs"]["wp"])
        else:
            wp_remaining = available_wp - plan["costs"]["wp"]
        from .combat_resource_pa_notifications import notify_resource_pa

        if getattr(caster, "effect_resource_raw_currents", None) is not None:
            from .combat_resource_pa_notifications import shift_resource_current

            shift_resource_current(
                preview, caster, 2, plan["costs"]["ap"], subtract=True
            )
            shift_resource_current(
                preview, caster, 3, plan["costs"]["mp"], subtract=True
            )
        else:
            before_ap = caster.ap
            caster.ap -= plan["costs"]["ap"]
            if caster.effect_stats is not None and 2 in caster.effect_stats:
                caster.effect_stats[2] = caster.ap
            notify_resource_pa(preview, caster, 2, before_current=before_ap)
            caster.mp -= plan["costs"]["mp"]
            if caster.effect_stats is not None and 3 in caster.effect_stats:
                caster.effect_stats[3] = caster.mp
        plan["extra_resource_payment"] = pay_extra_resources(
            caster, plan["costs"]["extra_resource_deltas"], fight=preview
        )
        payment_done = True

    facing_packets = begin_cast_facing(caster, plan, fight=preview, action_id=action_id)
    from .combat_ai_cast_history import record_authorized_cast

    record_authorized_cast(preview, caster.id, plan["spell_id"])
    dispatcher, effect_packets = runtime_factory(preview, plan)
    if not isinstance(dispatcher, EffectDispatcher) or not isinstance(
        effect_packets, list
    ):
        raise ValueError(
            "Runtime factory must return dispatcher and private packet list"
        )
    if getattr(preview, "rii_los_lesson_contract", None) is not None:
        from wakfu_server.achievements.rii_los_native import retire_before_cast

        retire_before_cast(
            preview,
            dispatcher,
            effect_packets,
            actor_id=caster.id,
            spell_id=plan["spell_id"],
            target=plan["target"],
            action_id=action_id,
        )
    if getattr(preview, "rii_area_lesson_contract", None) is not None:
        from wakfu_server.achievements.rii_area_runtime import begin

        begin(
            preview, source_id=caster.id, action_id=action_id, spell_id=plan["spell_id"]
        )
    execution_origin = normal_execution_origin(plan)
    outcomes = execute_entry_roots(
        preview,
        plan,
        caster,
        dispatcher,
        None,
        route=entry_route(caster, "player"),
        execution_origin=execution_origin,
        invocation_factory=EffectInvocation,
        active_scope=active_spell_scope,
        event_scope=cast_event_scope,
        roots_source=lambda: plan["effect_ids"],
        pay_resources=pay_resources,
    )
    if getattr(preview, "native_dj_dance", None) is not None:
        from .combat_native_dj_dance import record_committed_cast

        record_committed_cast(preview, plan, action_id=action_id)
    if getattr(preview, "_rii_area_pending", None) is not None:
        from wakfu_server.achievements.rii_area_runtime import finish

        finish(preview, effect_packets)
    if (getattr(preview, "native_encounter_scene", None) or {}).get(
        "descriptor", {}
    ).get("box_goals") is not None:
        from .combat_scene_box_goals import settle_cast

        settle_cast(
            preview, caster_id=caster.id, spell_id=plan["spell_id"], action_id=action_id
        )
    finish_mirrored_cast_facing(caster, plan, fight=preview)
    for opcode, payload in effect_packets:
        if (
            type(opcode) is not int
            or not 0 < opcode < 1 << 16
            or not isinstance(payload, bytes)
        ):
            raise ValueError("Invalid effect packet in transaction")
    # Packet source is the actual cast actor, while the connected player's
    # snapshot remains the owner/deck authority for the ordinary player route.
    cast_source = dict(character, id=caster.id)
    packets = (
        *facing_packets,
        (
            12588,
            cast_animation(
                fight.id,
                action_id,
                cast_source,
                plan["spell_id"],
                plan["target"],
                critical=critical,
                native_uid=plan["spell_uid"],
                native_level=plan["evaluation_level"],
            ),
        ),
        (
            12678,
            cast_notification(
                fight.id,
                action_id,
                cast_source,
                plan["spell_id"],
                plan["target"],
                critical=critical,
                native_uid=plan["spell_uid"],
                native_level=plan["evaluation_level"],
            ),
        ),
        *effect_packets,
    )
    from .combat_spell_usage import consume_usage

    consume_usage(preview, plan)
    if getattr(preview, "native_flex_possession", None) is not None:
        from .combat_flex_possession import observe_cast

        observe_cast(preview, caster.id, plan["spell_uid"], plan["spell_id"])
    if caster.effect_stats is not None and 4 in caster.effect_stats:
        wp_remaining = caster.effect_stats[4]
    return seal_entry_transaction(
        preview,
        plan,
        wp_remaining,
        outcomes,
        packets,
        event_start,
        source_state,
        action_id,
    )


_OWNED_PLAN_BUILDER = prepare_spell_cast
