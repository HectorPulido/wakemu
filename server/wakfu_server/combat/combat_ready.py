"""Prepare placement readiness and class initialization without partial commits."""

from copy import deepcopy
from .combat_runtime_messages import RuntimeMessages


def preview_readiness(fight, owner_id, ready, *, previous_native_action_id):
    """Apply the placement toggle and detect the single transition to active."""
    from .combat_native_action_ids import MAX_NATIVE_ACTION_ID

    if (
        type(previous_native_action_id) is not int
        or not 0 <= previous_native_action_id <= MAX_NATIVE_ACTION_ID
    ):
        raise ValueError("Invalid previous native action counter")
    if fight.phase == "active":
        if owner_id not in fight.ready_owners:
            raise ValueError("Readiness owner mismatch")
        return fight, False
    preview = deepcopy(fight)
    preview.ready(owner_id, ready, defer_first_turn=True)
    return preview, preview.phase == "active"


def prepare_ready(
    fight,
    owner_id,
    ready,
    *,
    initialize,
    stats_serializer,
    effects_serializer,
    runtime_stats_serializer=None,
    turn_end_provider=None,
    turn_start_provider=None,
    expiration_runtime_factory=None,
    previous_native_action_id=0,
):
    preview, starts = preview_readiness(
        fight, owner_id, ready, previous_native_action_id=previous_native_action_id
    )
    if not starts:
        return preview, None, ()
    # Capture the native baseline before innates modify characteristics. Empty
    # effect snapshots must precede initialization, otherwise they erase states.
    payloads = {}
    controlled_scene = getattr(preview, "native_controlled_scene_state_receipt", None)
    for actor in preview.actors.values():
        # The preview owns the actor instances being serialized. Runtime
        # serializers receive the matching Fight explicitly so identity-bound
        # state (such as completed QI retirement) is read from that same
        # transactional snapshot. Keep the legacy one-argument callback for
        # callers that do not provide a runtime serializer.
        stats = (
            runtime_stats_serializer(actor, preview)
            if runtime_stats_serializer is not None
            else stats_serializer(actor)
        )
        effects = effects_serializer()
        if getattr(preview, "native_order_trial_constructor", None) is not None:
            from .native_order_trial_encounter import policy_for
            from .native_order_trial_checkpoint import validate_fight
            from .combat_remote_effects import active_actor_effects

            policy = policy_for(preview)
            if actor.id == policy.owner_id:
                if getattr(preview, "native_order_trial", None) is None:
                    raise ValueError("Order Ready requires its initialized checkpoint")
                validate_fight(preview)
                effects = active_actor_effects(preview, actor.id)
        if (
            controlled_scene is not None
            and controlled_scene.get("actor_id") == actor.id
        ):
            # 13912 replaces the player's placement Qf before class initialization.
            from .combat_remote_effects import initial_controlled_scene_effects

            effects = initial_controlled_scene_effects(preview, actor.id)
        payloads[actor.id] = (stats, effects)
    placement_order = tuple(preview.order)
    preview, initialization = initialize(preview, 1)
    if getattr(preview, "native_order_trial_constructor", None) is not None:
        from .native_order_trial_resources import project
        from .native_order_trial_encounter import policy_for
        from .combat_wire import actor_state

        if project(preview):
            actor = preview.actors[policy_for(preview).owner_id]
            final_stats = (
                runtime_stats_serializer(actor, preview)
                if runtime_stats_serializer is not None
                else stats_serializer(actor)
            )
            initialization = tuple(initialization) + (
                (12873, actor_state(12873, preview.id, actor.id, final_stats)),
            )
    from .combat_scene_ball_resources import project as project_ball_resources

    if project_ball_resources(preview):
        from .combat_wire import actor_state

        actor = preview.actors[preview.native_ball_resource_constructor["owner_id"]]
        final_stats = (
            runtime_stats_serializer(actor, preview)
            if runtime_stats_serializer is not None
            else stats_serializer(actor)
        )
        initialization = tuple(initialization) + (
            (12873, actor_state(12873, preview.id, actor.id, final_stats)),
        )
    # Production initialization finalizes before 1003/1028 replay. Keep the
    # same fence for callers with a smaller initialization callback as well.
    preview.finalize_initial_turn()
    messages = RuntimeMessages(
        preview,
        stats_serializer=stats_serializer,
        runtime_stats_serializer=runtime_stats_serializer,
        turn_end_provider=turn_end_provider,
        turn_start_provider=turn_start_provider,
        expiration_runtime_factory=expiration_runtime_factory,
    )
    messages.action_id = 1  # reserve the transaction's native action identifier
    messages.native_action_id = previous_native_action_id
    # Compare only the original participants. Initial 307 births enter the
    # client's timeline separately when their creation packets execute.
    ready_order = tuple(identity for identity in preview.order if identity in payloads)
    packets = messages.combat_started(
        payloads,
        initialization_packets=initialization,
        setup_reordered=ready_order != placement_order,
    )
    return preview, messages, tuple(packets)
