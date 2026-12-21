"""Publish AI commits through the existing shared fight authority and ACKs."""

from ..native.native_control import effective_server_controlled
from wakfu_server.combat_automatic_npc_turn import requires_automatic_npc_turn_end

import time
import gzip
import uuid
from copy import deepcopy
from contextlib import nullcontext
import os

from ..context.native_context import encode_bytes
from ..planning.team_blackboard import observe, confirm
from .world_bridge import turn_catalogue_scope
from ..planning import turn_continuation


class _NoPublication(Exception):
    """Abort Registry adoption when the runner produced no public outcome."""


class AdvisoryDecisionFailure(Exception):
    """A planner data error before entering native action execution."""


class NativeActionMutationError(RuntimeError):
    """A rejected action changed a candidate that must never be published."""


_DECISION_FAILURE_LIMIT = 3


def _publish_native_transition(
    registry, fight_id, actor_id, transition, *, before=None, **publication
):
    """Use transfer-of-private-ownership only for the native shared types."""
    from wakfu_server.combat_shared import Registry, Transition
    from wakfu_server.combat_state import Fight
    from wakfu_server.combat_runtime_messages import RuntimeMessages

    if (
        type(registry) is Registry
        and type(transition) is Transition
        and type(transition.fight) is Fight
        and type(transition.runtime) is RuntimeMessages
    ):
        if before is not None and os.environ.get("WAKFU_FAST_NPC_PLAYBACK") == "1":
            from .npc_playback import project_packets

            # Keep the unmodified runner packets for continuation and replay.
            packets = project_packets(
                transition.runtime, actor_id, transition.packets, before=before
            )
            transition = Transition(transition.fight, transition.runtime, packets)
        result = registry.execute_prepared_server(
            fight_id, actor_id, transition, **publication
        )
        if before is not None and len(transition.fight.actors) > len(
            before.fight.actors
        ):
            try:
                from wakfu_server.wakia_bridge.placement_records import schedule_births

                schedule_births(before.fight, transition.fight)
            except Exception:
                # An optional catalog hint cannot invalidate a published action.
                pass
        return result
    return registry.execute_server(
        fight_id, actor_id, lambda candidate, runtime: transition, **publication
    )


def run_shared_turn(
    runtime,
    adapter,
    session,
    runner,
    *,
    prepare_candidate=None,
    expected_turn=None,
    expected_sequence=None,
    started_at=None,
    native_runner_authority=None,
    notify_progress=None,
):
    with turn_catalogue_scope(), turn_continuation.scope(publication_required=True):
        yield from _run_shared_turn(
            runtime,
            adapter,
            session,
            runner,
            prepare_candidate=prepare_candidate,
            expected_turn=expected_turn,
            expected_sequence=expected_sequence,
            started_at=started_at,
            native_runner_authority=native_runner_authority,
            notify_progress=notify_progress,
        )


def _run_shared_turn(
    runtime,
    adapter,
    session,
    runner,
    *,
    prepare_candidate=None,
    expected_turn=None,
    expected_sequence=None,
    started_at=None,
    native_runner_authority=None,
    notify_progress=None,
):
    from wakfu_server.combat_shared import Transition
    from wakfu_server.combat_preview_copy import scalar_actor_memo

    registry = adapter.registry
    continuation = turn_continuation.current()
    shared = registry.lookup(runtime.fight.id)
    preparation_started = time.monotonic()
    if started_at is not None:
        preparation_started = min(preparation_started, started_at)
    with shared.lock:
        registry._member(shared, session)
        current = shared.fight.current
        if (
            shared.runtime is None
            or current is None
            or not (
                effective_server_controlled(shared.fight, current)
                or requires_automatic_npc_turn_end(shared.fight, current)
            )
            or shared.runtime.awaiting_ack is not None
            or shared.runtime.pending
            or getattr(shared, "native_ai_turn_claim", None) is not None
            or expected_turn is not None
            and (current.id, shared.fight.turn_id) != expected_turn
            or expected_sequence is not None
            and shared.sequence != expected_sequence
        ):
            return
        actor_id, turn_id = current.id, shared.fight.turn_id
        claim = (actor_id, turn_id, uuid.uuid4().hex)
        shared.native_ai_turn_claim = claim

    def end_native_turn(candidate, native):
        if native is None or native.fight is not candidate:
            raise ValueError("Shared native encounter/runtime identity differs")
        if prepare_candidate is not None:
            prepare_candidate(native, session)
        return Transition(
            native.fight,
            native,
            tuple(
                native.end_automatic_npc_turn(actor_id, turn_id)
                if requires_automatic_npc_turn_end(candidate, candidate.current)
                else native.end_server_turn(actor_id, turn_id)
            ),
        )

    published = False
    try:
        for action_index in range(13):
            with shared.lock:
                registry._member(shared, session)
                current = shared.fight.current
                if (
                    getattr(shared, "native_ai_turn_claim", None) != claim
                    or shared.fight.phase != "active"
                    or current is None
                    or current.id != actor_id
                    or shared.fight.turn_id != turn_id
                    or shared.runtime.awaiting_ack is not None
                    or shared.runtime.pending
                ):
                    return
                before = observe(shared.fight)
                sequence = shared.sequence
                # Only consecutive advisory errors from the same published
                # state qualify. A commit, cancellation or engine error breaks
                # the streak. Never retain an exception or a private runtime.
                previous_failure = vars(shared).pop("native_ai_decision_failure", None)
                continuation.begin(shared.runtime, publication_revision=shared.sequence)
                clone_started = time.monotonic()
                # Use the same private scalar-map copies as Registry.execute_server.
                # One memo preserves aliases between the fight and its runtime.
                candidate, native = deepcopy(
                    (shared.fight, shared.runtime), scalar_actor_memo(shared.fight)
                )
                binding_started = time.monotonic()
                if native is None or native.fight is not candidate:
                    raise ValueError("Shared native encounter/runtime identity differs")
                if prepare_candidate is not None:
                    prepare_candidate(native, session)
                # Freeze all coordinator data while its authority is locked.
                # Native locks are capabilities encoded by the graph codec;
                # they must not be copied as ordinary mutable domain data.
                stage_started = time.monotonic()
                metadata = dict(vars(shared))
                metadata["fight"] = dict(nativeReference="runtime.fight")
                metadata["runtime"] = dict(nativeReference="runtime")
                from wakfu_server.combat_checkpoint_publication import (
                    CheckpointPublication,
                )

                receipt = shared.checkpoint_publication
                if isinstance(receipt, CheckpointPublication):
                    # This server-local persistence receipt proves identity,
                    # not another gameplay snapshot. Encoding its runtime
                    # would recursively embed the previous shared context.
                    # Preserve stale receipts as stale, without rejecting them.
                    metadata["checkpoint_publication"] = dict(
                        revision=receipt.revision,
                        sequence=receipt.sequence,
                        matchesCurrentFight=receipt.fight is shared.fight,
                        matchesCurrentRuntime=receipt.runtime is shared.runtime,
                    )
                metadata["lock"] = dict(
                    module=type(shared.lock).__module__,
                    name=type(shared.lock).__qualname__,
                    ownerThread=True,
                )
                native.native_ai_shared_context = gzip.compress(
                    encode_bytes(metadata), compresslevel=1, mtime=0
                )
                native.native_ai_preparation_started_at = preparation_started
                shared_preparation_ms = (time.monotonic() - stage_started) * 1000
            # The socket reader uses a nonblocking encounter lock. Wake it
            # after the next clone releases that lock, before computing the
            # next action. The final publication is covered by worker EOF.
            if published and notify_progress is not None:
                notify_progress()
            published = False
            if turn_id == 1 and action_index == 0:
                try:
                    from wakfu_server.wakia_bridge.placement_records import (
                        schedule_opening,
                    )

                    schedule_opening(candidate)
                except Exception:
                    # Speculative reads on the detached copy never gate a decision.
                    pass
            diagnostics = []
            transition = None
            failure = None
            try:
                automatic_end = requires_automatic_npc_turn_end(
                    native.fight, native.fight.current
                )
                if action_index == 12 or automatic_end:
                    fallback_context = nullcontext()
                    if os.environ.get("WAKFU_COMBAT_INCIDENT_DIR"):
                        try:
                            from wakfu_server.combat_npc_publication import (
                                npc_fallback_scope,
                            )

                            fallback_context = npc_fallback_scope(
                                native, actor_id, turn_id
                            )
                        except Exception:
                            pass
                    with fallback_context as fallback_incident:
                        packets = (
                            native.end_automatic_npc_turn(actor_id, turn_id)
                            if automatic_end
                            else native.end_server_turn(actor_id, turn_id)
                        )
                        if fallback_incident is not None:
                            fallback_incident.packets(packets)
                    diagnostics.append(
                        dict(
                            action={"type": "end_turn"},
                            reason=(
                                "ordinary_root_without_action_controller"
                                if automatic_end
                                else "native_action_budget_exhausted"
                            ),
                            sharedPreparationMs=shared_preparation_ms,
                        )
                    )
                    transition = Transition(native.fight, native, tuple(packets))
                else:
                    from ..native.native_commit_capability import shared_native_turn

                    with shared_native_turn(
                        native,
                        claim,
                        sequence,
                        issuer=native_runner_authority,
                    ) as native_commit_owned:
                        iterator = iter(runner(native))
                        try:
                            for packets, diagnostic in iterator:
                                diagnostics.append(
                                    dict(
                                        diagnostic,
                                        sharedPreparationMs=shared_preparation_ms,
                                    )
                                )
                                if packets:
                                    transition = Transition(
                                        native.fight, native, tuple(packets)
                                    )
                                    break
                        finally:
                            close = getattr(iterator, "close", None)
                            if callable(close):
                                close()
                    if transition is None:
                        raise _NoPublication()
            except _NoPublication:
                # A current owned NPC cannot wait forever for an action that
                # was never published. Discard this private result and run the
                # same fresh native end boundary as any rejected continuation.
                failure = ValueError("Native continuation produced no publication")
            except (
                ValueError,
                OSError,
                TypeError,
                AdvisoryDecisionFailure,
                NativeActionMutationError,
            ) as error:
                failure = error
            # Expensive queries and network I/O never hold the encounter lock.
            # A concurrent native transition invalidates this private result;
            # subsequent work still shares the original absolute deadline.
            with shared.lock:
                registry._member(shared, session)
                current = shared.fight.current
                if (
                    getattr(shared, "native_ai_turn_claim", None) != claim
                    or shared.fight.phase != "active"
                    or current is None
                    or current.id != actor_id
                    or shared.fight.turn_id != turn_id
                    or shared.runtime.awaiting_ack is not None
                    or shared.runtime.pending
                ):
                    return
                if shared.sequence != sequence:
                    continuation.discard()
                    continue
                if failure is None:
                    _publish_native_transition(
                        registry,
                        shared.fight.id,
                        actor_id,
                        transition,
                        before=shared.runtime,
                        expected_sequence=sequence,
                        incident_runtime=transition.runtime,
                        incident_packets=transition.packets,
                        incident_session=session,
                        incident_recipe=(
                            "live-server-end-turn"
                            if action_index == 12 or automatic_end
                            else "chosen-native-commit"
                        ),
                        incident_turn_id=turn_id,
                    )
                else:
                    continuation.discard()
                    if isinstance(failure, AdvisoryDecisionFailure):
                        if not effective_server_controlled(shared.fight, current):
                            return
                        key = (actor_id, turn_id, sequence)
                        attempts = 1
                        if previous_failure and previous_failure[0] == key:
                            attempts += previous_failure[1]
                        if attempts < _DECISION_FAILURE_LIMIT:
                            shared.native_ai_decision_failure = (key, attempts)
                            raise failure
                    # Discard the failed private pair. Earlier published actions
                    # remain authoritative; stage the native barrier afresh.
                    diagnostics = [
                        dict(
                            action={"type": "end_turn"},
                            reason=(
                                "repeated_ai_decision_failure"
                                if isinstance(failure, AdvisoryDecisionFailure)
                                else "shared_native_action_rejected"
                            ),
                            detail=str(failure),
                            error=type(failure).__name__,
                        )
                    ]

                    registry.execute_server(
                        shared.fight.id,
                        actor_id,
                        end_native_turn,
                        expected_sequence=sequence,
                        incident_session=session,
                        incident_recipe="live-server-end-turn",
                        incident_turn_id=turn_id,
                    )
                if shared.runtime.awaiting_ack is not None:
                    registry.arm_ack(shared.fight.id, shared.runtime.awaiting_ack)
                confirm(shared.runtime, before, diagnostics)
                if failure is None:
                    continuation.record_published_action(
                        shared.runtime,
                        diagnostics[-1].get("action"),
                        packets=transition.packets,
                    )
                    continuation.confirm(
                        shared.runtime,
                        action=diagnostics[-1].get("action"),
                        publication_revision=shared.sequence,
                    )
            published = True
            for diagnostic in diagnostics:
                yield [], dict(
                    diagnostic,
                    shared=True,
                    actorId=actor_id,
                    turnId=turn_id,
                    sharedCloneMs=(binding_started - clone_started) * 1000,
                    sharedBindingMs=(stage_started - binding_started) * 1000,
                )
    except GeneratorExit:
        # The consumer can disconnect after receiving a move. Preserve that
        # publication and queue the native barrier for remaining participants.
        with shared.lock:
            current = shared.fight.current
            if (
                getattr(shared, "native_ai_turn_claim", None) == claim
                and shared.fight.phase == "active"
                and current is not None
                and current.id == actor_id
                and shared.fight.turn_id == turn_id
                and shared.runtime.awaiting_ack is None
                and not shared.runtime.pending
            ):
                registry.execute_server(
                    shared.fight.id,
                    actor_id,
                    end_native_turn,
                    expected_sequence=shared.sequence,
                    incident_session=session,
                    incident_recipe="live-server-end-turn",
                    incident_turn_id=turn_id,
                )
                if shared.runtime.awaiting_ack is not None:
                    registry.arm_ack(shared.fight.id, shared.runtime.awaiting_ack)
        raise
    finally:
        with shared.lock:
            if getattr(shared, "native_ai_turn_claim", None) == claim:
                del shared.native_ai_turn_claim
