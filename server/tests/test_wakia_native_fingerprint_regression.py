from datetime import datetime, timezone
from decimal import Decimal
from collections import deque
from types import SimpleNamespace
import unittest
import hashlib
import io
import tracemalloc
import weakref
from unittest.mock import patch

from wakfu_server.wakia_bridge.wakfu_ai.context.native_context import (
    NativeGraph,
    _instance_fields,
    encode_bytes,
)
from wakfu_server.wakia_bridge.wakfu_ai.context.native_fingerprint import (
    fingerprint,
    _CompletePickler,
    _terrain_prefix,
    NativeLineages,
    lineage_scope,
)
from wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline import bounded


class NativeFingerprintTests(unittest.TestCase):
    def test_streaming_digest_matches_legacy_complete_pickle_bytes(self):
        shared = [b"payload", {"revision": 7}]
        graph = SimpleNamespace(left=shared, right=shared)
        graph.parent = graph
        for value in (graph, {"raw": bytes(200000), "graph": graph}):
            stream = io.BytesIO()
            _CompletePickler(stream, protocol=5).dump(value)
            self.assertEqual(
                fingerprint(value), hashlib.sha256(stream.getbuffer()).hexdigest()
            )
        before = fingerprint(graph)
        shared[1]["revision"] = 8
        self.assertNotEqual(before, fingerprint(graph))
        before = fingerprint(graph)
        graph.right = list(shared)
        self.assertNotEqual(before, fingerprint(graph))

    def test_large_raw_payload_does_not_allocate_another_serialized_graph(self):
        payload = bytes(8 * 1024 * 1024)
        tracemalloc.start()
        try:
            fingerprint({"payload": payload})
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, len(payload) // 2)

    def test_large_builtin_graph_honors_deadline_mid_serialization(self):
        graph = {str(index): [index] * 4 for index in range(20000)}
        now = [0.0]
        checks = [0]
        from wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline import (
            check as deadline_check,
        )

        def elapsed():
            checks[0] += 1
            if checks[0] > 4:
                now[0] = 2.0
            deadline_check()

        with bounded(1.0, clock=lambda: now[0]), patch(
            "wakfu_server.wakia_bridge.wakfu_ai.context.native_fingerprint.check",
            side_effect=elapsed,
        ), self.assertRaisesRegex(TimeoutError, "Native AI turn deadline"):
            fingerprint(graph)
        self.assertGreater(checks[0], 4)
        self.assertEqual(fingerprint(graph), fingerprint(graph))

    def test_deque_guard_includes_capacity_order_aliases_and_hidden_fields(self):
        class FutureQueue(deque):
            def __reduce__(self):
                raise AssertionError("Never execute a custom native reducer")

        queue = FutureQueue([1, 2], maxlen=3)
        queue.future = {"self": queue, "revision": 1}
        before = fingerprint(queue)
        queue.future["revision"] = 2
        self.assertNotEqual(before, fingerprint(queue))
        self.assertNotEqual(
            fingerprint(deque([1, 2], maxlen=3)), fingerprint(deque([1, 2], maxlen=4))
        )

    def test_complete_fields_slots_cycles_aliases_and_private_changes(self):
        class Native:
            __slots__ = ("__private", "__dict__")

            def __init__(self):
                self.__private = 3
                self.future = [b"complete"]
                self.alias = self.future
                self.cycle = self

            def __reduce__(self):
                raise AssertionError("Native reducer must never execute")

        value = Native()
        before = fingerprint(value)
        equivalent = Native()
        self.assertEqual(before, fingerprint(equivalent))
        value._Native__private = 4
        self.assertNotEqual(before, fingerprint(value))
        before = fingerprint(value)
        value.alias = list(value.future)
        self.assertNotEqual(before, fingerprint(value))

    def test_container_subclass_keeps_future_fields_and_self_references(self):
        class FutureList(list):
            pass

        value = FutureList([1, 2])
        value.future = {"parent": value, "revision": 7}
        before = fingerprint(value)
        value.future["revision"] = 8
        self.assertNotEqual(before, fingerprint(value))
        before = fingerprint(value)
        value.append(3)
        self.assertNotEqual(before, fingerprint(value))

    def test_hostile_dict_hooks_are_not_called_and_physical_entries_are_fingerprinted(
        self,
    ):
        class HostileDict(dict):
            __slots__ = ("__hidden", "__dict__")

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.__hidden = ["slot", b"preserved"]

            def items(self):
                raise AssertionError("custom items must not run")

            def __iter__(self):
                raise AssertionError("custom iteration must not run")

            def __getitem__(self, key):
                raise AssertionError("custom lookup must not run")

        stored = {"revision": 1}
        value = HostileDict({"stored": stored})
        value.alias = stored
        stored["owner"] = value
        before = fingerprint(value)
        dict.__setitem__(value, "stored", {"revision": 2})
        self.assertNotEqual(before, fingerprint(value))

    def test_callable_descriptors_and_data_are_not_executed(self):
        def forbidden():
            raise AssertionError("Do not execute callbacks")

        value = SimpleNamespace(
            callback=forbidden,
            date=datetime.now(timezone.utc),
            decimal=Decimal("1.3"),
            bytes=bytearray(b"raw"),
            view=memoryview(b"view"),
        )
        self.assertEqual(fingerprint(value), fingerprint(value))
        before = fingerprint(value)
        value.bytes[0] = 0
        self.assertNotEqual(before, fingerprint(value))

    def test_tracked_row_keeps_logical_owner_position_and_extra_fields(self):
        from wakfu_server.combat_retained_collections import (
            RetainedCollections,
            TrackedRow,
        )

        owner = RetainedCollections()
        row = TrackedRow(owner, 23, {"uid": 23})
        row._owner_anchor = owner
        row.future = {"revision": 1}
        fields = _instance_fields(row)
        self.assertEqual(list(fields), ["owner", "uid", "future"])
        self.assertIs(fields["owner"], owner)
        graph = NativeGraph(encode_bytes([row, owner]))
        row_ref, owner_ref = graph.root["items"]
        self.assertEqual(graph.resolve(row_ref)["fields"]["owner"], owner_ref)
        before = fingerprint(row)
        row.future["revision"] += 1
        self.assertNotEqual(before, fingerprint(row))
        before = fingerprint(row)
        owner.valid = False
        self.assertNotEqual(before, fingerprint(row))
        before = fingerprint(row)
        row.owner = None
        self.assertNotEqual(before, fingerprint(row))
        self.assertIs(_instance_fields(row)["_owner_anchor"], owner)

    def test_source_row_ignores_only_exact_derived_scalar_eligibility(self):
        from wakfu_server.combat_source_parent_index import OwnedStateSourceRow

        row = OwnedStateSourceRow(state_uid=7)
        before, wire = fingerprint(row), encode_bytes(row)
        for proof in (True, False, None):
            row._scalar_eligibility = proof
            self.assertEqual(before, fingerprint(row))
            self.assertEqual(wire, encode_bytes(row))
        row._scalar_eligibility = 1
        self.assertNotEqual(before, fingerprint(row))
        self.assertNotEqual(wire, encode_bytes(row))
        row["state_uid"] = 8
        self.assertIsNone(row._scalar_eligibility)
        self.assertNotEqual(before, fingerprint(row))
        self.assertNotEqual(wire, encode_bytes(row))

    def test_weak_reference_includes_referent_and_function_without_calling_it(self):
        class Owner:
            revision = 1

        calls = []

        def callback(reference):
            calls.append(reference)

        owner = Owner()
        reference = weakref.ref(owner, callback)
        before = fingerprint(reference)
        self.assertEqual(before, fingerprint(reference))
        self.assertNotEqual(before, fingerprint(weakref.ref(owner)))
        owner.revision += 1
        self.assertNotEqual(before, fingerprint(reference))
        self.assertEqual(calls, [])


class TerrainFingerprintTests(unittest.TestCase):
    def setUp(self):
        from wakfu_server.combat_geometry_snapshot import ImmutableTerrainSet
        from wakfu_server.combat_runtime_messages import RuntimeMessages
        from wakfu_server.combat_state import Fight

        self.terrain = ImmutableTerrainSet
        self.cells = [(x, 0, 0) for x in range(1024)]
        self.fight = Fight.__new__(Fight)
        self.fight.walkable = self.terrain(self.cells)
        self.fight.edges = self.terrain(zip(self.cells, self.cells[1:]))
        self.fight.position = self.cells[1]
        self.fight.resources = [6, 4]
        self.fight.alias = self.fight.resources
        runtime = RuntimeMessages.__new__(RuntimeMessages)
        runtime.fight = self.fight
        self.graph = {"runtime": runtime, "callback_owner": runtime}
        self.scope = NativeLineages()

    def test_prefix_matches_two_full_dumps_and_preserves_cross_references(self):
        with lineage_scope(self.scope):
            prefix = _terrain_prefix(self.graph)
            self.assertIsNotNone(prefix)
            self.assertIs(_terrain_prefix(self.graph), prefix)
            stream = io.BytesIO()
            writer = _CompletePickler(stream, protocol=5)
            writer.lineages = self.scope
            writer.dump((self.fight.walkable, self.fight.edges))
            writer.dump(self.graph)
            original = fingerprint(self.graph)
            self.assertEqual(original, hashlib.sha256(stream.getbuffer()).hexdigest())
            self.fight.position = tuple(list(self.cells[1]))
            self.assertNotEqual(original, fingerprint(self.graph))
            self.fight.position = self.cells[1]
            self.fight.resources[0] -= 1
            self.assertNotEqual(original, fingerprint(self.graph))
            self.fight.resources[0] += 1
            self.assertEqual(original, fingerprint(self.graph))
            self.fight.alias = list(self.fight.resources)
            self.assertNotEqual(original, fingerprint(self.graph))

    def test_replacement_eviction_and_concurrent_reads_are_isolated(self):
        from concurrent.futures import ThreadPoolExecutor

        with lineage_scope(self.scope):
            original = fingerprint(self.graph)
            edges = self.fight.edges
            for length in (1, 2, 3):
                self.fight.edges = self.terrain(
                    zip(self.cells[:length], self.cells[1:])
                )
                self.assertNotEqual(original, fingerprint(self.graph))
            self.fight.edges = edges
            self.assertEqual(original, fingerprint(self.graph))

        def read(index):
            with lineage_scope(NativeLineages()):
                return fingerprint(dict(self.graph, other=[index]))

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(
                list(pool.map(read, range(12))), list(map(read, range(12)))
            )

    def test_mutable_and_custom_terrain_take_complete_path(self):
        class CustomCell(tuple):
            pass

        self.assertIsNone(_terrain_prefix(self.graph))
        with lineage_scope(self.scope):
            self.fight.walkable = set(self.cells)
            self.assertIsNone(_terrain_prefix(self.graph))
            previous = fingerprint(self.graph)
            self.fight.walkable.pop()
            self.assertNotEqual(previous, fingerprint(self.graph))
            cell = CustomCell((1025, 0, 0))
            cell.metadata = []
            self.fight.walkable = self.terrain([*self.cells, cell])
            self.assertIsNone(_terrain_prefix(self.graph))
            previous = fingerprint(self.graph)
            cell.metadata.append(1)
            self.assertNotEqual(previous, fingerprint(self.graph))


if __name__ == "__main__":
    unittest.main()
