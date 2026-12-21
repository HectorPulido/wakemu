from copy import deepcopy
from types import SimpleNamespace
import time
import unittest
from unittest.mock import patch

from wakfu_server.wakia_bridge.wakfu_ai.bridge import jondo_entry


class _Runtime:
    def __init__(self):
        self.fight = SimpleNamespace(
            phase="active",
            current=SimpleNamespace(id=-7, position=(0, 0, 0)),
            turn_id=1,
        )
        self.awaiting_ack = None
        self.pending = []
        self.ends = 0

    def end_server_turn(self, actor_id, turn_id):
        self.ends += 1
        self.awaiting_ack = turn_id
        return [(9000, b"end")]


class _Oracle:
    def __init__(self, runtime):
        self.runtime = runtime
        self.identity = "source-1"
        self.identity_calls = 0
        self.commits = []

    def state_identity(self, runtime):
        self.identity_calls += 1
        return self.identity

    def commit(self, action, *, stats_serializer):
        self.commits.append(deepcopy(action))
        if action["type"] == "end_turn":
            return self.runtime.end_server_turn(-7, 1)
        return [(12588, b"action")]


class _Transport:
    def __init__(self, callback):
        self.callback = callback
        self.requests = []

    def request(self, endpoint, request, *, deadline):
        self.requests.append(deepcopy(request))
        return self.callback(request, len(self.requests))

    def close(self):
        self.closed = True


def _snapshot(oracle, *, excluded_actions=(), budget_ms=500):
    identity = oracle.state_identity(oracle.runtime)
    oracle.state_identity(oracle.runtime)
    return dict(
        protocol=1,
        source={"nativeIdentity": identity},
        board={"fixture": "compact"},
        native={},
        limits={"maxActions": 1},
    )


def _reply(request, action):
    return 200, dict(
        protocol=1,
        requestId=request["requestId"],
        source=deepcopy(request["source"]),
        action=action,
        alternatives=[],
    )


class FinalSnapshotIdentityTests(unittest.TestCase):
    def drive(self, oracle, transport):
        with patch.object(jondo_entry, "build_snapshot", _snapshot):
            return list(
                jondo_entry.run_prepared_turn(
                    oracle.runtime,
                    oracle,
                    object(),
                    transport,
                    deadline=time.monotonic() + 5,
                    max_actions=1,
                )
            )

    def test_decision_gc_overlap_separates_planning_from_native_execution(self):
        from wakfu_server.gc_pause_monitor import GCPauseMonitor

        clock = [0.0]
        monitor = GCPauseMonitor(callbacks=[], wall_clock=lambda: clock[0])

        def collect(seconds):
            monitor.callback("start", {"generation": 2})
            clock[0] += seconds
            monitor.callback("stop", {"generation": 2})

        def decide(request, count):
            collect(0.125)
            return _reply(request, {"type": "end_turn"})

        class Oracle(_Oracle):
            def commit(self, action, *, stats_serializer):
                collect(0.25)
                return super().commit(action, stats_serializer=stats_serializer)

        with patch.object(jondo_entry, "_GC_MONITOR", monitor):
            collect(0.5)
            packets, decision = self.drive(Oracle(_Runtime()), _Transport(decide))[0]
            self.assertEqual(packets, [(9000, b"end")])
            self.assertEqual(decision["decisionLongGcOverlapMs"], 375)
            self.assertEqual(decision["nativeCommitLongGcOverlapMs"], 250)
            self.assertEqual(decision["nativeCommitCatalogBatches"], 0)
            self.assertEqual(decision["nativeCommitCatalogFetchMs"], 0)
            self.assertGreaterEqual(decision["nativeCommitThreadCpuMs"], 0)
            self.assertGreaterEqual(decision["nativeCommitProcessCpuMs"], 0)
            self.assertEqual(
                jondo_entry._DecisionTrace().fields()["decisionLongGcOverlapMs"], 0
            )

    def test_slow_catalog_refs_survive_background_diagnostic_depth_limit(self):
        from wakfu_server import native_compiled_catalog as compiled
        from wakfu_server.combat_background_work import BackgroundDiagnostics
        from wakfu_server.native_catalog_index import BoundedByteCache

        backend = compiled.CompiledCatalogBackend(None, None, cache=BoundedByteCache())
        descriptor = dict(revision="a" * 64, collection="effects", count=4)

        class Oracle(_Oracle):
            def commit(self, action, *, stats_serializer):
                with patch.object(
                    backend, "_many_bytes", return_value={}
                ), patch.object(compiled, "time") as clock:
                    clock.perf_counter.side_effect = (1, 1.125)
                    backend.many_bytes(descriptor, [3049, "3093", "3049", "ignored"])
                return super().commit(action, stats_serializer=stats_serializer)

        transport = _Transport(lambda request, _: _reply(request, {"type": "end_turn"}))
        _, decision = self.drive(Oracle(_Runtime()), transport)[0]
        diagnostics = BackgroundDiagnostics()
        diagnostics.put(7, {"decision": decision})
        records, dropped = diagnostics.drain(7)
        self.assertEqual(dropped, 0)
        logged = records[0]["decision"]["slowCatalogRead"]
        self.assertEqual(logged["attempt"], 1)
        self.assertEqual(
            logged["collections"]["effects"],
            {"batches": 1, "seconds": 0.125, "refs": "3049,3093"},
        )

    def test_snapshot_identity_is_reused_after_reply_with_same_action_packets(self):
        runtime = _Runtime()
        oracle = _Oracle(runtime)
        action = {"type": "end_turn"}
        transport = _Transport(lambda request, _count: _reply(request, action))

        deliveries = self.drive(oracle, transport)

        # Build retains its initial/final checks. The caller's post-reply
        # identity becomes the before-action guard, removing the old fourth
        # whole-graph fingerprint without changing the chosen packet.
        self.assertEqual(oracle.identity_calls, 3)
        self.assertEqual(oracle.commits, [action])
        self.assertEqual(runtime.ends, 1)
        self.assertEqual(deliveries[0][0], [(9000, b"end")])
        self.assertEqual(transport.requests[0]["source"]["nativeIdentity"], "source-1")
        self.assertEqual(transport.requests[0]["board"], {"fixture": "compact"})

    def test_mutation_during_snapshot_or_planner_cannot_reach_commit(self):
        runtime = _Runtime()
        oracle = _Oracle(runtime)

        def stale_snapshot(current_oracle, **kwargs):
            request = _snapshot(current_oracle, **kwargs)
            current_oracle.identity = "source-2"
            return request

        with patch.object(jondo_entry, "build_snapshot", stale_snapshot):
            with self.assertRaisesRegex(ValueError, "Native source changed"):
                list(
                    jondo_entry.run_prepared_turn(
                        runtime,
                        oracle,
                        object(),
                        _Transport(
                            lambda request, _count: _reply(
                                request, {"type": "end_turn"}
                            )
                        ),
                        deadline=time.monotonic() + 5,
                        max_actions=1,
                    )
                )
        self.assertEqual(oracle.commits, [])
        self.assertEqual(runtime.ends, 0)

    def test_planner_retry_checks_source_before_reusing_snapshot(self):
        runtime = _Runtime()
        oracle = _Oracle(runtime)

        def stale_busy_reply(request, count):
            oracle.identity = "source-2"
            return 503, {"error": "busy"}

        transport = _Transport(stale_busy_reply)
        with patch.object(jondo_entry, "build_snapshot", _snapshot):
            with self.assertRaisesRegex(ValueError, "Native source changed"):
                list(
                    jondo_entry.run_prepared_turn(
                        runtime,
                        oracle,
                        object(),
                        transport,
                        deadline=time.monotonic() + 5,
                        max_actions=1,
                    )
                )
        self.assertEqual(len(transport.requests), 1)
        self.assertEqual(oracle.commits, [])

    def test_custom_reply_keeps_per_candidate_identity_fingerprint(self):
        class CustomAction(dict):
            pass

        runtime = _Runtime()
        oracle = _Oracle(runtime)
        action = CustomAction(type="end_turn")
        transport = _Transport(lambda request, _count: _reply(request, action))
        self.drive(oracle, transport)
        # Two build checks, the reply check, and conservative custom fallback.
        self.assertEqual(oracle.identity_calls, 4)

    def test_reuse_is_consumed_before_first_commit_attempt(self):
        runtime = _Runtime()
        oracle = _Oracle(runtime)
        rejected = {"type": "cast", "spellId": 99, "level": 1, "target": [1, 0, 0]}
        accepted = {"type": "cast", "spellId": 7, "level": 1, "target": [1, 0, 0]}

        def commit(action, *, stats_serializer):
            oracle.commits.append(deepcopy(action))
            if action["spellId"] == 99:
                raise ValueError("native reject")
            return [(12588, b"native")]

        oracle.commit = commit
        transport = _Transport(
            lambda request, _count: (
                200,
                dict(
                    protocol=1,
                    requestId=request["requestId"],
                    source=deepcopy(request["source"]),
                    action=rejected,
                    alternatives=[accepted],
                ),
            )
        )
        deliveries = self.drive(oracle, transport)

        # Snapshot's two guards, reply guard, rejection recheck, then a fresh
        # candidate guard. The stale reply identity is consumed at the first
        # attempted commit and cannot be reused for the alternative.
        self.assertEqual(oracle.identity_calls, 5)
        self.assertEqual(oracle.commits, [rejected, accepted])
        self.assertEqual(deliveries[0][0], [(12588, b"native")])

    def test_custom_validator_replacement_disables_identity_reuse(self):
        runtime = _Runtime()
        oracle = _Oracle(runtime)
        action = {"type": "end_turn"}
        transport = _Transport(lambda request, _count: _reply(request, action))
        original = jondo_entry.action_key

        def compatible_action_key(value):
            return original(value)

        with patch.object(jondo_entry, "action_key", compatible_action_key):
            self.drive(oracle, transport)
        self.assertEqual(oracle.identity_calls, 4)

    def test_json_tree_cycles_and_excessive_depth_fall_back_without_raising(self):
        cyclic = []
        cyclic.append(cyclic)
        deep = current = []
        for _ in range(80):
            child = []
            current.append(child)
            current = child
        self.assertFalse(jondo_entry._exact_json_tree(cyclic))
        self.assertFalse(jondo_entry._exact_json_tree(deep))


class DecisionResponseTests(unittest.TestCase):
    def test_slow_authority_read_is_separate_from_the_planner(self):
        with patch.object(jondo_entry, "time") as clock, patch.object(
            jondo_entry._LOG, "warning"
        ) as warning:
            clock.monotonic.side_effect = (0, 0.524, 1, 1.524)
            clock.process_time.side_effect = (0, 0.012, 1, 1.012)
            with jondo_entry._slow_native_stage("authorities", 7, 15, threshold=0.1):
                pass
            with jondo_entry._slow_native_stage("native_commit", 7, 15):
                pass
            warning.assert_called_once()
            self.assertEqual(warning.call_args.args[1:4], ("authorities", 7, 15))
            self.assertAlmostEqual(warning.call_args.args[-2], 524)

    def drive(self, callback):
        from wakfu_server.wakia_bridge.wakfu_ai.bridge import backend_selection

        runtime = _Runtime()
        actor = runtime.fight.current
        actor.controlled, actor.owner_id, actor.hp, actor.turn_count = (
            False,
            None,
            10,
            2,
        )
        runtime.fight.id, runtime.fight.actors = 1, {actor.id: actor}
        oracle, transport = _Oracle(runtime), _Transport(callback)
        authorities = dict(
            characters={}, monsters={}, decks={}, excluded_decks={}, registrations={}
        )
        with patch.object(
            jondo_entry, "load_authorities", return_value=authorities
        ), patch.object(jondo_entry, "NativeOracle", return_value=oracle), patch.object(
            jondo_entry, "NativeStats"
        ), patch.object(
            backend_selection, "pinned_endpoint", return_value="tcp://wakia:8091"
        ), patch.object(
            jondo_entry, "FramedClient", return_value=transport
        ), patch.object(
            jondo_entry, "build_snapshot", _snapshot
        ), patch.object(
            jondo_entry.time, "sleep"
        ):
            deliveries = list(
                jondo_entry.run_npc_turn(
                    runtime, viewer_character={"id": 7, "map_id": 1}
                )
            )
        self.assertTrue(transport.closed)
        self.assertEqual(runtime.ends, 1)
        self.assertEqual(runtime.awaiting_ack, 1)
        return oracle, transport, deliveries[-1][1]

    def test_invalid_wire_actions_reach_one_barrier_without_native_commit(self):
        for action in (
            {"type": "move", "path": {"x": 1}},
            {"type": "move", "path": [[True, 2, 3]]},
            {"type": "portal_travel", "destination": [1, 2]},
            {
                "type": "cast",
                "spellId": 1,
                "level": 2,
                "target": [1, 2, 3],
                "targetId": True,
            },
            {"type": "cast"},
            {"type": "end_turn", "extra": 1},
        ):
            with self.subTest(action=action):
                oracle, transport, diagnostic = self.drive(
                    lambda req, _: _reply(req, action)
                )
                self.assertEqual(oracle.commits, [])
                self.assertEqual(len(transport.requests), 1)
                self.assertEqual(diagnostic["stage"], "reply")
                self.assertEqual(diagnostic["reason"], "jondo_native_bridge_rejected")
                self.assertEqual(diagnostic["jondoStatus"], 200)
                self.assertGreaterEqual(diagnostic["fallbackElapsedMs"], 0)

    def test_only_capacity_is_retried_and_fallback_retains_safe_timings(self):
        timing = dict(
            scope="received_frame_to_completed_decision",
            parseMs=1,
            queueWaitMs=2,
            planningMs=3,
            totalMs=6,
        )
        for status, error_type, category, attempts in (
            (503, "Capacity", "capacity", 3),
            (503, "TimeoutException", "deadline", 1),
            (503, "TaskCanceledException", "cancelled", 1),
            (503, "Unexpected", "unavailable", 1),
            (400, "ArgumentException", "invalid_snapshot", 1),
        ):
            with self.subTest(category=category):
                response = dict(
                    error="private host text",
                    errorType=error_type,
                    serviceTiming=timing,
                )
                oracle, transport, diagnostic = self.drive(
                    lambda req, _: (status, response)
                )
                self.assertEqual(oracle.commits, [])
                self.assertEqual(len(transport.requests), attempts)
                self.assertEqual(diagnostic["decisionAttempts"], attempts)
                self.assertEqual(diagnostic["busyRetries"], attempts - 1)
                self.assertEqual(diagnostic["jondoServiceError"], category)
                self.assertEqual(diagnostic["jondoStatus"], status)
                self.assertEqual(diagnostic["jondoServiceTiming"], timing)
                self.assertGreaterEqual(
                    diagnostic["decisionPhaseElapsedMs"]["plannerRpc"], 0
                )
                self.assertNotIn("private host text", str(diagnostic))

    def test_legacy_capacity_recovers_without_replaying_actions(self):
        def callback(request, count):
            if count == 1:
                return 503, {"error": "WakIA decision capacity reached"}
            return _reply(request, {"type": "end_turn"})

        oracle, transport, diagnostic = self.drive(callback)
        self.assertEqual(oracle.commits, [{"type": "end_turn"}])
        first, second = transport.requests
        self.assertNotEqual(first["requestId"], second["requestId"])
        self.assertEqual(first["source"], second["source"])
        self.assertEqual(diagnostic["busyRetries"], 1)
        self.assertIsNone(diagnostic["jondoServiceError"])

    def test_movement_history_uses_actual_destinations_and_resets_on_cast(self):
        runtime = _Runtime()
        runtime.fight.id = 1
        oracle = _Oracle(runtime)
        actions = [
            dict(type="move", path=[[1, 0, 0], [2, 0, 0]]),
            dict(type="cast", spellId=10, level=1, target=[2, 0, 0], targetId=None),
            dict(type="portal_travel", destination=[0, 0, 0]),
            dict(type="end_turn"),
        ]
        transport = _Transport(
            lambda request, index: _reply(request, actions[index - 1])
        )

        def commit(action, *, stats_serializer):
            if action["type"] == "move":
                runtime.fight.current.position = (1, 0, 0)
            if action["type"] == "portal_travel":
                runtime.fight.current.position = (0, 0, 0)
            return _Oracle.commit(oracle, action, stats_serializer=stats_serializer)

        oracle.commit = commit
        with patch.object(jondo_entry, "build_snapshot", _snapshot):
            list(
                jondo_entry.run_prepared_turn(
                    runtime, oracle, object(), transport, deadline=time.monotonic() + 5
                )
            )
        self.assertEqual(oracle.commits, actions)
        visited = [
            request["native"]["visitedDestinations"] for request in transport.requests
        ]
        self.assertEqual(visited[1], [[0, 0, 0], [1, 0, 0]])
        self.assertEqual(visited[2], [[1, 0, 0]])


if __name__ == "__main__":
    unittest.main()
