"""Isolate shared NPC preparation failures from the owner's transport."""
from .combat_effective_control import effective_server_controlled
from .combat_automatic_npc_turn import requires_automatic_npc_turn_end
from .combat_background_work import NATIVE_WORK
import time
import uuid


def run_shared_npc_attempt(shared, operation, failed, *, clock=time.monotonic):
    # Check the stable executor before loading and hashing the AI SDK. A job
    # remains registered while queued as well as while its turn claim is live.
    status = NATIVE_WORK.status(("native-ai", id(shared)))
    if status == "duplicate":
        return False
    if not shared.lock.acquire(blocking=False):
        return False
    try:
        actor = shared.fight.current
        runtime = shared.runtime
        if (
            shared.fight.phase != "active"
            or actor is None
            or not (
                effective_server_controlled(shared.fight, actor)
                or requires_automatic_npc_turn_end(shared.fight, actor)
            )
            or runtime is None
            or runtime.awaiting_ack is not None
            or runtime.pending
            or getattr(shared, "native_ai_turn_claim", None) is not None
        ):
            return False
        identity = (actor.id, shared.fight.turn_id)
        previous = getattr(shared, "native_npc_retry", None)
        if previous is not None and previous[0] == identity and clock() < previous[1]:
            return False
        if getattr(shared, "native_npc_retry_claim", None) is not None:
            return False
        if status == "capacity" and not requires_automatic_npc_turn_end(
            shared.fight, actor
        ):
            # Do not load a fresh SDK snapshot just to reject a background
            # submission. Foreground-only encounters still need the reader.
            from .wakia_bridge.wakfu_ai.bridge.world_background import admission

            if admission(shared) in (None, "defer_shared_native_work"):
                return False
        # The AI bridge freezes SharedFight metadata with its lossless graph
        # codec. A primitive token preserves identity without an opaque object.
        claim = uuid.uuid4().hex
        shared.native_npc_retry_claim = claim
    finally:
        shared.lock.release()
    try:
        # The client is already timing this turn. SDK validation and the
        # detached job copy can trigger a full collection before the worker
        # enters its window. Share the same bounded allowance for both.
        from .combat_gc_window import AI_TURN_COLLECTION

        with AI_TURN_COLLECTION:
            operation()
    except (EOFError, OSError, MemoryError):
        raise  # Transport/resource failures keep their existing cleanup path.
    except Exception as error:
        with shared.lock:
            shared.native_npc_retry = (identity, clock() + 2.0)
        try:
            failed(identity, error)
        except (EOFError, OSError, MemoryError):
            raise
        except Exception as diagnostic_error:
            # Do not let diagnostic formatting undo the gameplay boundary.
            # Keep bounded type-only evidence: messages can contain secrets.
            with shared.lock:
                shared.native_npc_retry_diagnostic_failure = {
                    "actor_id": identity[0],
                    "turn_id": identity[1],
                    "original_error_type": type(error).__name__[:128],
                    "diagnostic_error_type": type(diagnostic_error).__name__[:128],
                }
        return False
    finally:
        with shared.lock:
            if getattr(shared, "native_npc_retry_claim", None) == claim:
                shared.native_npc_retry_claim = None
    with shared.lock:
        # Submission can return after a worker has already recorded failure.
        # Clear only the retry state that this foreground attempt observed.
        if getattr(shared, "native_npc_retry", None) is previous:
            shared.native_npc_retry = None
    return True
