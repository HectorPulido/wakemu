"""Separate Jondo turn adapter; native World alone publishes game actions."""

import json
import math
import os
import time
import uuid
import logging
from contextlib import contextmanager

from wakfu_server.gc_pause_monitor import MONITOR as _GC_MONITOR
from wakfu_server.native_compiled_catalog import compiled_read_timing

from ..native.native_oracle import NativeOracle
from ..native.native_stats import NativeStats
from ..native.native_store import load_authorities
from ..native.native_control import effective_server_controlled
from ..native.native_deadline import bounded, check
from ..transport.framed import FramedClient
from ..transport.endpoint import tcp_address
from .jondo_snapshot import build_snapshot

_LOG = logging.getLogger(__name__)
_NATIVE_SNAPSHOT = build_snapshot
_NATIVE_FRAMED_CLIENT = FramedClient


@contextmanager
def _advisory_stage(continuation, stage):
    """Classify malformed planner data only, outside native guards and commits."""
    try:
        yield
    except (AttributeError, LookupError, ArithmeticError) as error:
        if continuation is None or not continuation.publication_required:
            raise
        from .world_shared import AdvisoryDecisionFailure

        raise AdvisoryDecisionFailure(f"{stage}: {type(error).__name__}") from error


@contextmanager
def _slow_native_stage(stage, actor_id, turn_id, spell_id=None, *, threshold=1.0):
    """Observe atomic work without retaining native state or an ACK interval."""
    wall, cpu = time.monotonic(), time.process_time()
    try:
        yield
    finally:
        elapsed = time.monotonic() - wall
        cpu_elapsed = time.process_time() - cpu
        if elapsed >= threshold:
            try:
                _LOG.warning(
                    "Slow native AI stage=%s actor=%s turn=%s spell=%s wall_ms=%.3f cpu_ms=%.3f",
                    stage,
                    actor_id,
                    turn_id,
                    spell_id if type(spell_id) is int else None,
                    elapsed * 1000,
                    cpu_elapsed * 1000,
                )
            except Exception:
                # A diagnostic sink must not replace a native result/error.
                pass


def action_key(action):
    return json.dumps(action, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _service_timing(reply):
    timing = reply.get("serviceTiming") if isinstance(reply, dict) else None
    if (
        not isinstance(timing, dict)
        or timing.get("scope") != "received_frame_to_completed_decision"
    ):
        return None
    result = {}
    for name in ("parseMs", "queueWaitMs", "planningMs", "totalMs"):
        value = timing.get(name)
        if type(value) not in (int, float):
            return None
        try:
            value = float(value)
        except OverflowError:
            return None
        if not math.isfinite(value) or value < 0:
            return None
        result[name] = value
    return dict(result, scope="received_frame_to_completed_decision")


def _service_failure(status, reply):
    """Emit stable categories without forwarding remote exception text."""
    if status == 400:
        return "invalid_snapshot"
    if status != 503:
        return "unexpected_status"
    if isinstance(reply, dict):
        kind = reply.get("errorType")
        if kind == "TimeoutException":
            return "deadline"
        if kind in ("OperationCanceledException", "TaskCanceledException"):
            return "cancelled"
        if kind == "Capacity" or (
            kind is None
            and reply.get("error") in ("WakIA decision capacity reached", "busy")
        ):
            return "capacity"
    return "unavailable"


def _valid_action(action):
    """Validate wire shape before indexing fields or staging a native action."""
    if not isinstance(action, dict):
        return False
    from ..planning.turn_continuation import _cell

    kind = action.get("type")
    if kind == "end_turn":
        return set(action) == {"type"}
    if kind == "move":
        path = action.get("path")
        return (
            set(action) == {"type", "path"}
            and isinstance(path, list)
            and bool(path)
            and all(_cell(cell) for cell in path)
        )
    if kind == "portal_travel":
        return set(action) == {"type", "destination"} and _cell(
            action.get("destination")
        )
    return (
        kind == "cast"
        and not set(action) - {"type", "spellId", "level", "targetId", "target"}
        and type(action.get("spellId")) is int
        and type(action.get("level")) is int
        and _cell(action.get("target"))
        and (action.get("targetId") is None or type(action["targetId"]) is int)
    )


def checked_actions(reply, request):
    if (
        not isinstance(reply, dict)
        or type(reply.get("protocol")) is not int
        or reply.get("protocol") != 1
        or reply.get("requestId") != request["requestId"]
        or reply.get("source") != request["source"]
    ):
        raise ValueError("WakIA decision belongs to a foreign native source")
    actions = [reply.get("action")]
    alternatives = reply.get("alternatives", [])
    if not isinstance(alternatives, list) or len(alternatives) > 32:
        raise ValueError("Invalid WakIA alternative actions")
    actions.extend(alternatives)
    seen = set()
    for action in actions:
        if not _valid_action(action):
            raise ValueError("Invalid WakIA chosen action")
        key = action_key(action)
        if key not in seen:
            seen.add(key)
            yield action


_NATIVE_CHECKED_ACTIONS = checked_actions
_NATIVE_ACTION_KEY = action_key


def _exact_json_tree(value, *, max_depth=64):
    """Prove reply traversal has no custom Python callbacks before reusing identity."""
    active = set()

    def visit(node, depth):
        if depth > max_depth:
            return False
        if node is None or type(node) in (bool, int, float, str):
            return True
        if type(node) not in (list, dict):
            return False
        identity = id(node)
        if identity in active:
            return False
        active.add(identity)
        try:
            if type(node) is list:
                return all(visit(item, depth + 1) for item in node)
            return all(
                type(key) is str and visit(item, depth + 1)
                for key, item in node.items()
            )
        finally:
            active.remove(identity)

    return visit(value, 0)


class _DecisionTrace:
    """Per-decision metrics survive bridge fallback without retaining the request."""

    def __init__(self):
        self.begin("preparation")

    def begin(self, stage):
        self.started = time.monotonic()
        self.gc_started = _GC_MONITOR.wall_clock()
        self.commit_gc_ms = 0.0
        self.commit_thread_ms = self.commit_process_ms = self.commit_fetch_ms = 0.0
        self.commit_fetches = 0
        self.slow_reads = None
        self.slow_rpc = None
        self.stage = stage
        self.phases = dict(snapshot=0.0, plannerRpc=0.0, nativeCommit=0.0)
        self.attempts = self.retries = 0
        self.status = self.timing = self.service_error = None

    def fields(self):
        phases = self.phases.copy()
        now = time.monotonic()
        if self.stage == "snapshot":
            phases["snapshot"] += (now - self.snapshot_started) * 1000
        return dict(
            decisionPhaseElapsedMs=phases,
            decisionAttempts=self.attempts,
            busyRetries=self.retries,
            decisionElapsedMs=(now - self.started) * 1000,
            decisionLongGcOverlapMs=_GC_MONITOR.long_pause_overlap_ms(
                self.gc_started, _GC_MONITOR.wall_clock()
            ),
            nativeCommitLongGcOverlapMs=self.commit_gc_ms,
            nativeCommitThreadCpuMs=self.commit_thread_ms,
            nativeCommitProcessCpuMs=self.commit_process_ms,
            nativeCommitCatalogFetchMs=self.commit_fetch_ms,
            nativeCommitCatalogBatches=self.commit_fetches,
            **({"slowCatalogRead": self.slow_reads} if self.slow_reads else {}),
            **({"slowPlannerRequest": self.slow_rpc} if self.slow_rpc else {}),
            jondoServiceTiming=self.timing,
            jondoStatus=self.status,
            jondoServiceError=self.service_error,
        )


def _finish_turn(runtime, actor_id, turn_id, trace, reason, **details):
    fields = trace.fields()
    started = time.monotonic()
    with _slow_native_stage("native_turn_barrier", actor_id, turn_id):
        packets = runtime.end_server_turn(actor_id, turn_id)
    return packets, dict(
        action={"type": "end_turn"},
        planner="jondo",
        reason=reason,
        stage=trace.stage,
        fallbackElapsedMs=(time.monotonic() - started) * 1000,
        **fields,
        **details,
    )


def run_prepared_turn(
    runtime,
    oracle,
    serializer,
    transport,
    *,
    deadline,
    max_actions=12,
    max_rejections=8,
    _trace=None,
):
    """Certify only chosen actions; a rejected choice never spends resources."""
    fight = runtime.fight
    actor_id, turn_id = fight.current.id, fight.turn_id
    trace = _trace or _DecisionTrace()

    def current_position():
        current = runtime.fight.current
        if current is not None and current.id == actor_id:
            position = getattr(current, "position", None)
            if position is not None:
                return tuple(position)
        return None

    # A successful cast changes the tactical situation and permits returning
    # through earlier cells (for example attack, then flee through a portal).
    # Movement alone must not repeatedly undo its own destination choices.
    position = current_position()
    movement_destinations = {position} if position is not None else set()
    turn_actions = []
    from ..planning import turn_continuation

    continuation = turn_continuation.current()
    if continuation is not None and continuation.publication_required:
        confirmed_destinations, confirmed_actions = continuation.confirmed_actions(
            runtime
        )
        movement_destinations.update(confirmed_destinations)
        turn_actions.extend(confirmed_actions)
    for _ in range(max_actions):
        fight = runtime.fight
        if (
            fight.phase != "active"
            or fight.current is None
            or (fight.current.id, fight.turn_id) != (actor_id, turn_id)
            or runtime.awaiting_ack is not None
            or runtime.pending
        ):
            return
        if time.monotonic() >= deadline:
            break
        rejected, failures = [], []
        committed = False
        prepared = None
        geometry = []
        trace.begin("decision")
        # Re-query the same unchanged source with rejection feedback before
        # giving up. A legal alternative must not disappear behind one invalid
        # Jondo suggestion caused by advisory Dofus/Wakfu differences.
        for retry in range(3):
            fight = runtime.fight
            if (
                fight is None
                or fight.phase != "active"
                or fight.current is None
                or (fight.current.id, fight.turn_id) != (actor_id, turn_id)
                or runtime.awaiting_ack is not None
                or runtime.pending
            ):
                return
            with bounded(deadline):
                check()
                trace.snapshot_started = time.monotonic()
                trace.stage = "snapshot"
                budget_ms = max(
                    1, min(2000, int((deadline - time.monotonic()) * 1000) - 100)
                )
                if (
                    prepared is not None
                    and oracle.state_identity(runtime)
                    != prepared["source"]["nativeIdentity"]
                ):
                    # Another transition invalidates both cached facts and
                    # legality failures belonging to the previous source.
                    prepared = None
                    rejected, failures = [], []
                if prepared is None:
                    with _advisory_stage(continuation, "snapshot"):
                        geometry.clear()
                        separate = (
                            type(transport) is _NATIVE_FRAMED_CLIENT
                            and build_snapshot is _NATIVE_SNAPSHOT
                        )
                        prepared = build_snapshot(
                            oracle,
                            excluded_actions=rejected,
                            budget_ms=budget_ms,
                            **({"geometry_sink": geometry} if separate else {}),
                        )
                check()
                budget_ms = max(
                    1, min(2000, int((deadline - time.monotonic()) * 1000) - 100)
                )
                # Keep prepared facts private to this unchanged-source retry
                # group. Every RPC still owns fresh custody and feedback data.
                request = dict(
                    prepared,
                    requestId=uuid.uuid4().hex,
                    source=dict(prepared["source"]),
                    excludedActions=[*prepared.get("excludedActions", ()), *rejected],
                    limits=dict(prepared.get("limits", {}), budgetMs=budget_ms),
                    native=dict(
                        prepared.get("native", {}),
                        turnActions=[dict(row) for row in turn_actions],
                        visitedDestinations=[
                            list(cell) for cell in sorted(movement_destinations)
                        ],
                    ),
                )
                snapshot_ms = (time.monotonic() - trace.snapshot_started) * 1000
                trace.phases["snapshot"] += snapshot_ms
                trace.stage = "plannerRpc"
                rpc_started = time.monotonic()
                trace.attempts += 1
                trace.status = trace.timing = trace.service_error = None
                try:
                    with _advisory_stage(continuation, "request"):
                        status, reply = transport.request(
                            "/jondo/decide",
                            request,
                            deadline=deadline,
                            **({"geometry": geometry[0]} if geometry else {}),
                        )
                except RecursionError as error:
                    raise ValueError("WakIA response exceeds JSON depth") from error
                finally:
                    rpc_ms = (time.monotonic() - rpc_started) * 1000
                    trace.phases["plannerRpc"] += rpc_ms
            trace.status = status
            trace.timing = _service_timing(reply)
            if (
                rpc_ms >= 50
                and type(transport) is _NATIVE_FRAMED_CLIENT
                and transport.last_timing is not None
                and (trace.slow_rpc is None or rpc_ms > trace.slow_rpc["elapsedMs"])
            ):
                # The service interval overlaps the wait for the reply header.
                # Keep it paired with this attempt even if the planner retries.
                trace.slow_rpc = dict(
                    attempt=trace.attempts,
                    elapsedMs=rpc_ms,
                    service=trace.timing,
                    **transport.last_timing,
                )
            if status != 200:
                trace.service_error = _service_failure(status, reply)
                if trace.service_error == "capacity" and retry < 2:
                    with _slow_native_stage(
                        "identity_busy_reply", actor_id, turn_id
                    ), bounded(deadline):
                        if (
                            oracle.state_identity(runtime)
                            != request["source"]["nativeIdentity"]
                        ):
                            raise ValueError(
                                "Native source changed during WakIA decision"
                            )
                    fight = runtime.fight
                    if (
                        fight is None
                        or fight.phase != "active"
                        or fight.current is None
                        or (fight.current.id, fight.turn_id) != (actor_id, turn_id)
                        or runtime.awaiting_ack is not None
                        or runtime.pending
                    ):
                        return
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("Native AI turn deadline reached")
                    # Capacity errors can clear while another owner finishes.
                    # Keep the same source and existing attempt/deadline budget;
                    # no rejected native effect or payment is replayed here.
                    trace.retries += 1
                    time.sleep(min(0.025, remaining))
                    if time.monotonic() >= deadline:
                        raise TimeoutError("Native AI turn deadline reached")
                    with bounded(deadline):
                        if (
                            oracle.state_identity(runtime)
                            != request["source"]["nativeIdentity"]
                        ):
                            raise ValueError(
                                "Native source changed during WakIA capacity retry"
                            )
                    continue
                if trace.service_error == "deadline":
                    raise TimeoutError("WakIA planning deadline reached")
                raise ValueError(
                    f"WakIA service rejected decision ({status}, {trace.service_error})"
                )
            trace.stage = "reply"
            with _slow_native_stage("identity_reply", actor_id, turn_id), bounded(
                deadline
            ):
                reply_identity = oracle.state_identity(runtime)
                if reply_identity != request["source"]["nativeIdentity"]:
                    raise ValueError("Native source changed during WakIA decision")
            reusable_reply_identity = (
                _exact_json_tree(reply)
                and checked_actions is _NATIVE_CHECKED_ACTIONS
                and action_key is _NATIVE_ACTION_KEY
            )
            with _advisory_stage(continuation, "reply"):
                candidates = list(checked_actions(reply, request))
            trace.stage = "validation"
            # An end-turn suggestion is used after this reply's concrete
            # alternatives have had their own native validation opportunity.
            if rejected:
                candidates.sort(key=lambda action: action.get("type") == "end_turn")
            for action in candidates:
                key = action_key(action)
                if key in rejected:
                    continue
                if action.get("type") == "end_turn" and rejected and retry < 2:
                    continue
                if reusable_reply_identity:
                    # A decoded JSON reply has no user callbacks between the
                    # post-RPC source guard and first candidate. Reuse the
                    # identity once; later candidates get a fresh guard.
                    before = reply_identity
                    reusable_reply_identity = False
                else:
                    with _slow_native_stage(
                        "identity_candidate", actor_id, turn_id, action.get("spellId")
                    ), bounded(deadline):
                        before = oracle.state_identity(runtime)
                try:
                    destination = None
                    coordination_draft = None
                    coordination_unknown = None
                    if action.get("type") == "move" and action.get("path"):
                        destination = tuple(action["path"][-1])
                    elif action.get("type") == "portal_travel" and action.get(
                        "destination"
                    ):
                        destination = tuple(action["destination"])
                    if destination is not None and destination in movement_destinations:
                        raise ValueError(
                            "Movement revisits a destination without an intervening cast"
                        )
                    if action.get("type") == "cast":
                        # Native LOS projection contains opaque callbacks and
                        # cannot be preempted by the cooperative deadline. Do
                        # not spend the action's commit budget on optional
                        # corridor advice; confirmed damage still updates focus.
                        coordination_unknown = "corridor_evidence_unavailable"
                    # commit() prepares the chosen action on its private native
                    # transaction, validates it and stages all packets before
                    # adoption. No advisory forecast is ever adopted here.
                    commit_started = time.monotonic()
                    gc_started = _GC_MONITOR.wall_clock()
                    thread_started = time.thread_time()
                    process_started = time.process_time()
                    trace.stage = "nativeCommit"
                    try:
                        with compiled_read_timing(
                            details=True
                        ) as reads, _slow_native_stage(
                            "native_commit", actor_id, turn_id, action.get("spellId")
                        ), bounded(
                            deadline
                        ):
                            commit_kwargs = dict(stats_serializer=serializer)
                            if (
                                action.get("type") == "cast"
                                and type(oracle) is NativeOracle
                                and build_snapshot is _NATIVE_SNAPSHOT
                            ):
                                from .jondo_commit_records import prime_cast_records

                                prime_cast_records(action, request["spells"], deadline)
                            if action.get("type") == "end_turn":
                                from .jondo_facing import defensive_facing

                                evidence = defensive_facing(
                                    request, geometry=geometry[0] if geometry else None
                                )
                                if evidence is not None:
                                    commit_kwargs["defensive_facing"] = evidence
                            packets = oracle.commit(action, **commit_kwargs)
                    finally:
                        commit_ms = (time.monotonic() - commit_started) * 1000
                        trace.phases["nativeCommit"] += commit_ms
                        trace.commit_thread_ms += (
                            time.thread_time() - thread_started
                        ) * 1000
                        trace.commit_process_ms += (
                            time.process_time() - process_started
                        ) * 1000
                        trace.commit_fetch_ms += reads["seconds"] * 1000
                        trace.commit_fetches += reads["batches"]
                        if reads["seconds"] >= 0.01 and (
                            trace.slow_reads is None
                            or reads["seconds"] > trace.slow_reads["seconds"]
                        ):
                            # Numeric references would exceed the background
                            # diagnostic depth limit as individual list items.
                            trace.slow_reads = dict(
                                reads,
                                attempt=trace.attempts,
                                collections={
                                    name: dict(
                                        row, refs=",".join(map(str, row["refs"]))
                                    )
                                    for name, row in reads["collections"].items()
                                },
                            )
                        trace.commit_gc_ms += _GC_MONITOR.long_pause_overlap_ms(
                            gc_started, _GC_MONITOR.wall_clock()
                        )
                except (ValueError, TypeError) as error:
                    with _slow_native_stage(
                        "identity_rejection", actor_id, turn_id, action.get("spellId")
                    ), bounded(deadline):
                        if oracle.state_identity(runtime) != before:
                            from .world_shared import NativeActionMutationError

                            raise NativeActionMutationError(
                                "Rejected WakIA action mutated native state"
                            ) from error
                    rejected.append(key)
                    failure = dict(
                        action=action, error=type(error).__name__, detail=str(error)
                    )
                    if action.get("type") == "cast" and turn_continuation._cell(
                        action.get("target")
                    ):
                        # Nested cell arrays exceed the World log metadata depth.
                        (
                            failure["targetX"],
                            failure["targetY"],
                            failure["targetZ"],
                        ) = action["target"]
                    failures.append(failure)
                    if len(rejected) >= max_rejections:
                        break
                    continue
                position = current_position()
                observed = dict(type=action["type"])
                if action.get("type") == "cast":
                    observed["spellId"] = action["spellId"]
                if type(action.get("targetId")) is int:
                    observed["targetId"] = action["targetId"]
                if isinstance(action.get("target"), (tuple, list)):
                    observed["target"] = list(action["target"])
                elif destination is not None and position is not None:
                    observed["target"] = list(position)
                turn_actions.append(observed)
                if action.get("type") == "cast":
                    movement_destinations = (
                        {position} if position is not None else set()
                    )
                elif destination is not None and position is not None:
                    movement_destinations.update(
                        turn_continuation.published_movement_cells(
                            fight.id, actor_id, packets
                        )
                    )
                    movement_destinations.add(position)
                yield packets, dict(
                    protocol=1,
                    planner="jondo",
                    requestId=request["requestId"],
                    source=request["source"],
                    action=action,
                    coordinationDraft=coordination_draft,
                    coordinationUnknown=coordination_unknown,
                    rejectedActions=failures,
                    phaseElapsedMs=dict(
                        snapshot=snapshot_ms, plannerRpc=rpc_ms, nativeCommit=commit_ms
                    ),
                    **trace.fields(),
                    jondoElapsedMs=reply.get("elapsedMs"),
                    plannerDiagnostics=(
                        [
                            item[:320]
                            for item in reply.get("diagnostics", [])[:64]
                            if isinstance(item, str)
                        ]
                        if isinstance(reply.get("diagnostics"), list)
                        else []
                    ),
                    jondoPlanReused=reply.get("planReused", False),
                    **(
                        dict(
                            jondoGeometryReused=transport.last_geometry_reused,
                            jondoPayloadBytes=transport.last_payload_bytes,
                        )
                        if type(transport) is _NATIVE_FRAMED_CLIENT
                        else {}
                    ),
                    strategyId=reply.get("strategyId", "normal-jondo"),
                    strategyMode=reply.get("strategyMode", "normal"),
                    strategyReason=reply.get("strategyReason"),
                )
                committed = True
                if action.get("type") == "end_turn":
                    return
                trace.begin("turn_barrier")
                break
            if committed or len(rejected) >= max_rejections:
                break
        if not committed:
            break
    fight = runtime.fight
    if (
        fight.phase == "active"
        and fight.current is not None
        and (fight.current.id, fight.turn_id) == (actor_id, turn_id)
        and runtime.awaiting_ack is None
        and not runtime.pending
    ):
        # The native turn barrier remains available after a network/decision
        # allowance. It preserves existing client ACK and FIFO publication.
        yield _finish_turn(
            runtime, actor_id, turn_id, trace, "jondo_native_turn_barrier"
        )


def run_npc_turn(
    runtime,
    *,
    store=None,
    viewer_character=None,
    monsters=None,
    stats_serializer=None,
    shared_adapter=None,
    session=None,
    world_context=None,
):
    """Use the existing owner/Registry interface without the legacy planner."""
    if world_context is not None:
        from .world_host import execute

        yield from execute(runtime, world_context, run_npc_turn)
        return
    if session is not None:
        if shared_adapter is None:
            raise ValueError("Shared WakIA requires its encounter coordinator")
        from .world_shared import run_shared_turn
        from ..native.native_commit_capability import _WORLD_NATIVE_RUNNER

        yield from run_shared_turn(
            runtime,
            shared_adapter,
            session,
            lambda candidate: run_npc_turn(
                candidate,
                store=store,
                viewer_character=viewer_character,
                monsters=monsters,
                stats_serializer=stats_serializer,
            ),
            native_runner_authority=_WORLD_NATIVE_RUNNER,
        )
        return
    if (
        runtime.fight is None
        or runtime.fight.current is None
        or runtime.fight.phase != "active"
        or runtime.awaiting_ack is not None
        or runtime.pending
    ):
        return
    from wakfu_server.combat_automatic_npc_turn import requires_automatic_npc_turn_end

    actor_id, turn_id = runtime.fight.current.id, runtime.fight.turn_id
    if requires_automatic_npc_turn_end(runtime.fight, runtime.fight.current):
        yield runtime.end_automatic_npc_turn(actor_id, turn_id), dict(
            action={"type": "end_turn"},
            planner="jondo",
            reason="ordinary_root_without_action_controller",
        )
        return
    if not effective_server_controlled(runtime.fight, runtime.fight.current):
        return
    from psycopg import Error as DatabaseError

    from ..planning.turn_continuation import current

    owner = current()
    shared_transport = owner is not None and owner.publication_required
    transport = None
    trace = _DecisionTrace()
    try:
        entered = time.monotonic()
        preparation = getattr(runtime, "native_ai_preparation_started_at", entered)
        if type(preparation) not in (int, float) or not math.isfinite(preparation):
            raise ValueError("Invalid WakIA owner preparation clock")
        started = min(entered, preparation)
        deadline = started + (20 if runtime.fight.current.turn_count == 1 else 10)
        with bounded(deadline):
            # This fresh read precedes the decision clock. A stalled pool or
            # transaction must be distinguishable from planner or cast time.
            with _slow_native_stage("authorities", actor_id, turn_id, threshold=0.1):
                authorities = load_authorities(
                    runtime, store, monsters, viewer_id=viewer_character["id"]
                )
            if not hasattr(runtime, "tactical_encounter_id"):
                runtime.tactical_encounter_id = (
                    getattr(runtime.fight, "native_ai_fight_uuid", None)
                    or uuid.uuid4().hex
                )
            flags = dict(
                native_area_callbacks=os.environ.get("WAKFU_NATIVE_AREA_CALLBACKS", "0")
                == "1",
                native_start_events=os.environ.get("WAKFU_COMBAT_START_EVENTS", "1")
                == "1",
                native_environment={
                    key: value
                    for key, value in os.environ.items()
                    if key.startswith("WAKFU_NATIVE_")
                },
            )
            oracle = NativeOracle(
                runtime,
                characters=authorities["characters"],
                monsters=authorities["monsters"],
                decks=authorities["decks"],
                excluded_decks=authorities["excluded_decks"],
                viewer_id=viewer_character["id"],
                flags=flags,
            )
            serializer = NativeStats(
                characters=authorities["characters"],
                monsters=authorities["monsters"],
                fight_id=runtime.fight.id,
                registrations=authorities["registrations"],
                map_id=viewer_character["map_id"],
            )
            from .backend_selection import pinned_endpoint

            endpoint = pinned_endpoint(runtime, expected_backend="jondo")
            if not endpoint.startswith("tcp://"):
                raise ValueError("WakIA requires explicit TCP framing")
            host, port = tcp_address(endpoint)
            if shared_transport:
                transport = owner.planner_channel
                if transport is not None and transport.address != (host, port):
                    transport.close()
                    transport = owner.planner_channel = None
            if transport is None:
                transport = FramedClient(host, port, timeout=20)
                if shared_transport:
                    owner.planner_channel = transport
        # Candidate work uses short bounded scopes inside the driver. Do not
        # retain an AI deadline across yielded FIFO delivery or the final native
        # turn barrier, matching the existing World action driver's contract.
        yield from run_prepared_turn(
            runtime, oracle, serializer, transport, deadline=deadline, _trace=trace
        )
    except (ValueError, TypeError, OSError, DatabaseError) as error:
        fight = runtime.fight
        if (
            fight.phase == "active"
            and fight.current is not None
            and (fight.current.id, fight.turn_id) == (actor_id, turn_id)
            and runtime.awaiting_ack is None
            and not runtime.pending
        ):
            yield _finish_turn(
                runtime,
                actor_id,
                turn_id,
                trace,
                "jondo_native_bridge_rejected",
                error=type(error).__name__,
                detail=str(error)[:320],
            )
    finally:
        if transport is not None and not shared_transport:
            transport.close()
