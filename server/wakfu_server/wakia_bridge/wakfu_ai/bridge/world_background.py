"""Detached shared NPC turns; socket delivery stays with session readers."""

from copy import deepcopy
from threading import Event
import time

from .world_sources import bind_private_sources, rift_admission_reason
from .world_shared import run_shared_turn
from ..native.native_control import effective_server_controlled


def admission(shared):
    """Older engine images remain on their existing foreground path."""
    try:
        from wakfu_server.combat_expiration_provider import OwnedExpirationFactory
        from wakfu_server.combat_background_work import NATIVE_WORK
    except ModuleNotFoundError as error:
        if error.name not in {
            "wakfu_server.combat_expiration_provider",
            "wakfu_server.combat_background_work",
        }:
            raise
        return "server_capability_missing"
    if getattr(shared.fight, "rift_wave_state", None) is not None:
        if not shared.lock.acquire(blocking=False):
            return "defer_shared_native_work"
        try:
            if getattr(shared.runtime, "clock", time.monotonic) is not time.monotonic:
                return "custom_clock_unqualified"
            provider = getattr(shared.runtime, "expiration_runtime_factory", None)
            if type(provider) is not OwnedExpirationFactory:
                return "legacy_lifecycle_providers"
            return rift_admission_reason(shared, provider)
        finally:
            shared.lock.release()
    if getattr(shared.runtime, "clock", time.monotonic) is not time.monotonic:
        return "custom_clock_unqualified"
    provider = getattr(shared.runtime, "expiration_runtime_factory", None)
    if type(provider) is not OwnedExpirationFactory:
        return "legacy_lifecycle_providers"
    return None


class BackgroundTurn:
    def __init__(
        self,
        shared,
        adapter,
        session,
        runner,
        store,
        viewer,
        monsters,
        diagnostics,
        *,
        native_runner_authority=None,
    ):
        self.shared, self.adapter, self.session = shared, adapter, session
        self.queued_at = time.monotonic()
        self.runner, self.store = runner, store
        self.native_runner_authority = native_runner_authority
        self.viewer, self.monsters = deepcopy((viewer, monsters))
        self.diagnostics = diagnostics
        self.owner = (session.account_id, session.generation, session.character_id)
        self.cancelled = Event()
        self.signal = None
        self.claim = None
        self.actor_id = shared.fight.current.id
        self.turn_id = shared.fight.turn_id
        self.sequence = shared.sequence
        self.runtime = shared.runtime

    def cancel(self):
        self.cancelled.set()
        if self.signal is not None:
            self.signal.close()
        with self.shared.lock:
            if (
                self.claim is not None
                and getattr(self.shared, "native_ai_turn_claim", None) == self.claim
            ):
                self.shared.native_ai_turn_claim = None

    def prepare(self, runtime, session):
        if self.cancelled.is_set():
            raise ValueError("Background native work was cancelled")
        self.claim = getattr(self.shared, "native_ai_turn_claim", None)
        bind_private_sources(runtime, session)

    def notify_progress(self):
        # Older World readers expect only EOF on a blocking socket pair.
        if self.cancelled.is_set() or self.signal is None:
            return
        try:
            if not self.signal.getblocking():
                self.signal.send(b"\x01")
        except OSError:
            # A full socket already has a pending wakeup. Disconnects or
            # cancellation may also have closed either end of the pair.
            pass

    def __call__(self):
        from wakfu_server.performance_profiler import PROFILER

        try:
            from wakfu_server.combat_gc_window import AI_TURN_COLLECTION
        except ModuleNotFoundError as error:
            # The bridge also runs against older World images.
            if error.name != "wakfu_server.combat_gc_window":
                raise
            from contextlib import nullcontext

            AI_TURN_COLLECTION = nullcontext()

        wall, cpu = time.perf_counter(), time.thread_time()
        failed = True
        try:
            with AI_TURN_COLLECTION:
                failed = self._execute()
        finally:
            if self.signal is not None:
                self.signal.close()
            PROFILER.observe(
                "combat.ai_turn.background",
                time.perf_counter() - wall,
                time.thread_time() - cpu,
                error=failed,
            )

    def _execute(self):
        from wakfu_server.performance_profiler import PROFILER

        started_at = time.monotonic()
        queue_wait_ms = max(0.0, (started_at - self.queued_at) * 1000)
        PROFILER.observe("combat.ai_turn.queue_wait", queue_wait_ms / 1000, 0.0)
        try:
            if self.cancelled.is_set():
                return False
            for _, diagnostic in run_shared_turn(
                self.runtime,
                self.adapter,
                self.session,
                lambda native: self.runner(
                    native,
                    store=self.store,
                    viewer_character=self.viewer,
                    monsters=self.monsters,
                    stats_serializer=None,
                ),
                prepare_candidate=self.prepare,
                expected_turn=(self.actor_id, self.turn_id),
                expected_sequence=self.sequence,
                started_at=started_at,
                native_runner_authority=self.native_runner_authority,
                notify_progress=self.notify_progress,
            ):
                self.diagnostics.put(
                    self.owner,
                    dict(
                        event="combat_monster_tactical_action",
                        fight_id=self.shared.fight.id,
                        decision=diagnostic,
                        background=True,
                        queue_wait_ms=queue_wait_ms,
                    ),
                )
            return False
        except Exception as error:
            with self.shared.lock:
                current = self.shared.fight.current
                if (
                    not self.cancelled.is_set()
                    and self.shared.fight.phase == "active"
                    and current is not None
                    and (current.id, self.shared.fight.turn_id)
                    == (self.actor_id, self.turn_id)
                ):
                    self.shared.native_npc_retry = (
                        (self.actor_id, self.turn_id),
                        time.monotonic() + 2.0,
                    )
            self.diagnostics.put(
                self.owner,
                dict(
                    event="combat_background_native_failed",
                    fight_id=self.shared.fight.id,
                    actor_id=self.actor_id,
                    turn_id=self.turn_id,
                    error_type=type(error).__name__,
                    reason=str(error)[:512],
                ),
            )
            return True


def schedule(
    shared,
    adapter,
    session,
    runner,
    store,
    viewer,
    monsters,
    diagnostics,
    *,
    wakeup=None,
    expected_turn=None,
    native_runner_authority=None,
):
    from wakfu_server.combat_background_work import NATIVE_WORK

    if not shared.lock.acquire(blocking=False):
        return "busy"
    try:
        adapter.registry._member(shared, session)
        current = shared.fight.current
        if (
            shared.fight.phase != "active"
            or current is None
            or expected_turn is not None
            and (current.id, shared.fight.turn_id) != expected_turn
            or not effective_server_controlled(shared.fight, current)
            or shared.runtime.awaiting_ack is not None
            or shared.runtime.pending
        ):
            return "stale"
        previous = getattr(shared, "native_npc_retry", None)
        if (
            previous is not None
            and previous[0] == (current.id, shared.fight.turn_id)
            and time.monotonic() < previous[1]
        ):
            return "backoff"
        key = ("native-ai", id(shared))
        status = NATIVE_WORK.status(key)
        if status is not None:
            return status
        if getattr(shared, "native_ai_turn_claim", None) is not None:
            return "duplicate"
        job = BackgroundTurn(
            shared,
            adapter,
            session,
            runner,
            store,
            viewer,
            monsters,
            diagnostics,
            native_runner_authority=native_runner_authority,
        )
        # The shared identity fences recycled IDs and limits even stale work
        # from a previous actor/turn to one outstanding job for this encounter.
        if wakeup is not None:
            job.signal = wakeup.arm(session, shared)
        submitted = False
        try:
            status = NATIVE_WORK.submit(key, job)
            submitted = status == "submitted"
            return status
        finally:
            if not submitted and job.signal is not None:
                job.signal.close()
                wakeup.close()
    finally:
        shared.lock.release()
