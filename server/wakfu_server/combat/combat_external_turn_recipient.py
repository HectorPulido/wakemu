"""Explicit Wakemu caller policy for owned-turn recipients, preserving null Qe.

Native eZR.l(null) keeps the listener target. The server owns turn publication
and supplies its actual participant separately; this is a reconstruction policy,
not a fabricated source runner or a change to native null-source rebinding.
"""

from contextlib import contextmanager

_SCOPE = "_wakemu_owned_turn_recipient_scope"


@contextmanager
def owned_turn_recipient_scope(fight, context):
    from .combat_turn_events import validate_turn_boundary_context

    validate_turn_boundary_context(context, fight=fight)
    previous = getattr(fight, _SCOPE, None)
    if previous is not None:
        raise ValueError("Nested owned turn recipient publication")
    setattr(fight, _SCOPE, context)
    try:
        yield
    finally:
        delattr(fight, _SCOPE)


def owned_turn_end_in_progress(fight):
    from .combat_turn_events import validate_turn_boundary_context

    context = getattr(fight, _SCOPE, None)
    if context is None or context["phase"] != "end":
        return False
    validate_turn_boundary_context(context, fight=fight)
    return True


def permits_owned_swap_population(dispatcher, effect, invocation):
    """Find the marked partner for a paired end-of-turn exchange.

    The listener runs on the owner. Its unbounded fcE group chooses the
    partner by the original state-source criterion, then sends that single
    recipient to both the swap and the retained return listener.
    """
    boundary = invocation.native_turn_boundary_context
    if not (
        isinstance(boundary, dict)
        and boundary.get("event_id") == 1002
        and boundary.get("actor_id") == invocation.caster_id == invocation.target_id
        and invocation.native_trigger_context is None
        and invocation.native_explicit_target
        and invocation.native_replayed_spell_variant is not None
        and effect.get("effect_class") == 330
        and effect.get("parameter_count") == 0
        and effect.get("area_class") == "anD"
        and effect.get("native_target_selector") == {"class": "fcE", "mask": 0}
        and effect.get("criteria", "").lstrip().startswith("HasStateFromUser(")
        and len(effect.get("children", ())) == 2
    ):
        return False
    swap, listener = (
        dispatcher.effects.get(str(child), {}) for child in effect["children"]
    )
    return (
        swap.get("effect_class") == 422
        and listener.get("effect_class") == 330
        and listener.get("application_flag") == "EFFECT_CASTER"
        and tuple(listener["target_masks"][5] or ()) == (1037,)
        and len(listener["children"]) == 1
        and dispatcher.effects.get(str(listener["children"][0]), {}).get("effect_class")
        == 422
    )


def owned_turn_state_pair(fight, source, *, entry, original, definition):
    """Resolve EFFECT_CARRIER → EFFECT_CASTER for a reverse end-turn listener.

    These two operands belong to the retained state itself. The turn publisher
    can attest both without fabricating a triggering effect or changing the
    default null-source selection used by unrelated external events.
    """
    from .combat_event_replay import NativeExternalEvent

    if not (
        isinstance(source, NativeExternalEvent)
        and source.event_ids == (1002,)
        and source.channel == 60
        and source.turn_boundary_context is not None
        and definition["event_caster_code"] == 2
        and definition["event_target_code"] == 3
        and original.state_uid is not None
        and original.caster_id != original.target_id
    ):
        return None
    carrier = qualified_boundary_actor(fight, turn_context=source.turn_boundary_context)
    if not (
        source.manager_actor_id == entry.manager_id == original.target_id == carrier.id
        and entry.generic_effect == original.reference
        and any(
            state.uid == original.state_uid
            and state.target_id == carrier.id
            and state.caster_id == original.caster_id
            and original.reference in state.effect_ids
            for state in carrier.state_ledger.entries
        )
    ):
        return None
    return carrier.id, original.caster_id


def external_turn_recipient(fight, source, *, target_code, original_target):
    from .combat_event_replay import NativeExternalEvent
    from .combat_turn_events import validate_turn_boundary_context

    if (
        not isinstance(source, NativeExternalEvent)
        or target_code != 5
        or source.turn_boundary_context is None
    ):
        return original_target
    context = source.turn_boundary_context
    validate_turn_boundary_context(context, fight=fight)
    if getattr(fight, _SCOPE, None) is not context:
        raise ValueError("Unattested owned turn recipient publication")
    if source.event_ids != (context["event_id"],):
        raise ValueError("Owned turn recipient event mismatch")
    actor = fight.actors.get(context["actor_id"])
    if actor is None or actor is not fight.current:
        raise ValueError("Owned turn recipient actor mismatch")
    return actor.id


def external_turn_caster(fight, source, *, caster_code, original_caster):
    """Bind a turn listener's source-caster selector to the owned turn actor.

    The server supplies the participant as boundary facts, without inventing a
    triggering effect runner. Native selector 4 is source caster; the Rii state
    lesson's global end-turn listener uses it to measure hero/sack distance.
    """
    from .combat_event_replay import NativeExternalEvent

    if (
        not isinstance(source, NativeExternalEvent)
        or caster_code != 4
        or source.turn_boundary_context is None
    ):
        return original_caster
    context = source.turn_boundary_context
    if source.event_ids != (context["event_id"],):
        raise ValueError("Owned turn caster event mismatch")
    return qualified_boundary_actor(fight, turn_context=context).id


def qualified_boundary_actor(fight, *, turn_context=None, movement_context=None):
    """Actual caller participant; this supplies no native triggering runner."""
    if turn_context is not None and movement_context is not None:
        raise ValueError("Ambiguous external participant boundary")
    if movement_context is not None:
        from .combat_external_movement_recipient import committed_movement_actor

        return committed_movement_actor(fight, movement_context)
    if turn_context is None:
        return None
    from .combat_turn_events import validate_turn_boundary_context

    validate_turn_boundary_context(turn_context, fight=fight)
    if getattr(fight, _SCOPE, None) is not turn_context:
        raise ValueError("Unattested owned turn recipient publication")
    actor = fight.actors.get(turn_context["actor_id"])
    if actor is None or actor is not fight.current:
        raise ValueError("Owned turn recipient actor mismatch")
    return actor


def external_movement_recipient(fight, source, *, target_code, original_target):
    from .combat_event_replay import NativeExternalEvent

    if (
        not isinstance(source, NativeExternalEvent)
        or target_code != 5
        or source.movement_boundary_context is None
    ):
        return original_target
    if source.event_ids != (1005,):
        raise ValueError("Committed movement recipient event mismatch")
    return qualified_boundary_actor(
        fight, movement_context=source.movement_boundary_context
    ).id
