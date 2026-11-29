"""Execution-local Qe.bfs target storage; Qe.f does not alter bft or caster."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from .combat_trigger_value_modifier import NativeRunnerAmount
from .combat_runner_cell import bind_runner_cell, runner_cell_invocation

_SAMARILION_DAMAGE_SCOPE = ContextVar("samarilion_damage_link", default=None)


@dataclass
class NativeRunnerTarget:
    uid: int
    family: int
    target_id: int | None


def bind_runner_target(runner, invocation):
    if not isinstance(runner, NativeRunnerAmount):
        raise ValueError("Missing actual native runner target owner")
    bind_runner_cell(runner, invocation)
    existing = getattr(runner, "native_target_binding", None)
    if existing is None:
        runner.native_target_binding = NativeRunnerTarget(
            runner.uid, runner.family, invocation.target_id
        )
    else:
        current_runner_target(runner, invocation.target_id)
    return runner.native_target_binding


def current_runner_target(runner, original_target):
    binding = getattr(runner, "native_target_binding", None)
    if binding is None:
        return original_target
    if (
        not isinstance(binding, NativeRunnerTarget)
        or binding.uid != runner.uid
        or binding.family != runner.family
        or binding.target_id is not None
        and type(binding.target_id) is not int
    ):
        raise ValueError("Invalid live native Qe target binding")
    return binding.target_id


def runner_target_invocation(runner, invocation):
    return runner_cell_invocation(
        runner,
        replace(
            invocation, target_id=current_runner_target(runner, invocation.target_id)
        ),
    )


@contextmanager
def samarilion_damage_scope(fight, inv, runner, recalculate):
    """Expose the current ordinary eXt calculation only during incoming L2."""
    token = _SAMARILION_DAMAGE_SCOPE.set((fight, inv, runner, recalculate))
    try:
        yield
    finally:
        _SAMARILION_DAMAGE_SCOPE.reset(token)


def _redirect_samarilion_link(fight, source, invocation, runner, binding, target):
    from .combat_event_replay import NativeEventSource
    from .combat_native_container import resolve_state_container

    scope = _SAMARILION_DAMAGE_SCOPE.get()
    if (
        scope is None
        or scope[0] is not fight
        or scope[2] is not runner
        or not isinstance(source, NativeEventSource)
        or source.native_events_verified is not True
        or source.channel != 2
        or 2 not in source.event_ids
        or source.value < 1
        or source.target_id != scope[1].target_id
        or source.manager_actor_id != source.target_id
        or source.caster_id != scope[1].caster_id
        or source.cell != scope[1].cell
        or invocation.state_uid is None
        or invocation.native_trigger_context is None
    ):
        return False
    state = resolve_state_container(fight, invocation.state_uid)
    boss, linked = fight.actors.get(source.target_id), fight.actors.get(target)
    registration = getattr(fight, "native_summon_registrations", {}).get(target, {})
    if (
        state.reference != 4663
        or 240519 not in state.effect_ids
        or state.target_id != source.target_id
        or state.caster_id != target
        or boss is None
        or boss.hp != 1
        or not any(entry is state for entry in boss.state_ledger.entries)
        or linked is None
        or linked.hp <= 0
        or registration.get("actor_id") != target
        or registration.get("caster_id") != boss.id
        or registration.get("authority", {}).get("breed_id") != 4228
        or getattr(linked, "native_summon_source", {}).get("ref") != 4228
    ):
        return False

    # eWK changes Qe.bfs before n(null). Keep the actual Qe, caster and bft.
    prior = binding.target_id
    binding.target_id = target
    try:
        scope[3](runner_target_invocation(runner, scope[1]))
    except Exception:
        binding.target_id = prior
        raise
    return True


def redirect_source_runner(fight, invocation, ratio, on_target):
    from .combat_final_modifier import triggering_runner_source
    from .combat_native_actor_lookup import native_actor
    from .combat_state_managers import registered_area_pv

    source = triggering_runner_source()
    if source is None:
        if invocation.native_trigger_context is not None:
            raise ValueError("Missing actual direct-trigger/PS.fLP source runner")
        return False  # Original eZR.J(null) can return null.
    if (
        invocation.native_trigger_context is not None
        and invocation.native_trigger_context.get("uid") != source.uid
    ):
        raise ValueError("Stale native redirection source UID")
    runner = source.runner_modifier
    if (
        not isinstance(runner, NativeRunnerAmount)
        or runner.uid != source.uid
        or runner.family != source.effect_action_id
    ):
        raise ValueError("Missing actual live source runner target/amount authority")
    binding = getattr(runner, "native_target_binding", None)
    if not isinstance(binding, NativeRunnerTarget):
        raise ValueError("Native source runner target consumption is unaudited")
    current_runner_target(runner, source.target_id)
    target = invocation.target_id if on_target else invocation.caster_id
    if (
        target is not None
        and native_actor(fight, target) is None
        and registered_area_pv(fight, target) is None
    ):
        raise ValueError("Missing actual redirection target PV")
    if ratio == -2:
        if (
            invocation.reference == 240520
            and not on_target
            and _redirect_samarilion_link(
                fight, source, invocation, runner, binding, target
            )
        ):
            return True
        raise ValueError(
            "Native source n(null) modifier replay requires recalculation authority"
        )
    binding.target_id = target
    if ratio > 0:
        runner.mutate(0, ratio, True)
    return True
