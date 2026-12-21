"""Differential checks for published directed terrain and its binary projection."""

from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import random
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from wakfu_server import combat_encounter_native as native
from wakfu_server import combat_geometry as geometry
from wakfu_server import prepared_geometry
from wakfu_server.spatial_native import get_spatial, NativeSpatialError


def graph(cells, edges, map_id=777):
    return dict(map_id=map_id, cells=cells, edges=edges)


def encode(data):
    return json.dumps(data, separators=(",", ":")).encode()


def published(data):
    raw = encode(data)
    with (
        patch.object(prepared_geometry, "published_artifact", return_value=None),
        patch.object(geometry.protocol_catalog, "exists", return_value=True),
        patch.object(geometry.protocol_catalog, "_read_published", return_value=raw),
    ):
        return geometry._load_geometry(data["map_id"])


class NativeEncounterTests(unittest.TestCase):
    def setUp(self):
        self.clear()
        self.addCleanup(self.clear)

    @staticmethod
    def clear():
        with native._lock:
            native._packed.clear()
        with geometry._encounter_components_lock:
            geometry._encounter_components.clear()

    def test_directed_component_with_pruned_bridge_and_origin_rejections(self):
        a, b, low, high, far, one_way = (
            (-1, 0, -2),
            (0, 0, 0),
            (1, 0, 0),
            (1, 0, 4),
            (2, 0, 0),
            (3, 0, 0),
        )
        edges = [(a, b), (b, low), (b, high), (low, far), (high, far)]
        edges += [(v, u) for u, v in edges] + [(far, one_way)]
        data = graph([a, b, low, high, far, one_way], edges)
        terrain = published(data)
        self.assertIsNotNone(terrain._encounter_source)
        with (
            patch.object(
                geometry, "_compute_encounter_component", side_effect=AssertionError
            ),
            patch.object(native, "kernel_call", wraps=native.kernel_call) as kernel,
        ):
            for origin in (a, b):
                self.assertEqual(
                    geometry.encounter_component(terrain, origin), ({a, b}, {(1, 0)})
                )
            self.assertEqual(kernel.call_count, 1)
            self.assertEqual(
                geometry.encounter_component(terrain, far), ({far}, {(1, 0)})
            )
            self.assertEqual(
                geometry.encounter_component(terrain, one_way), ({one_way}, set())
            )
            with self.assertRaisesRegex(ValueError, "Player occupies ambiguous"):
                geometry.encounter_component(terrain, low)
            with self.assertRaisesRegex(ValueError, "Player is outside"):
                geometry.encounter_component(terrain, (9, 9, 9))

    def test_differential_directed_maps_and_stacked_columns(self):
        rng = random.Random(123)
        for _ in range(24):
            cells = [
                (x, y, z)
                for x in range(14)
                for y in range(12)
                for z in range(2)
                if rng.random() < (0.88 if z == 0 else 0.15)
            ]
            edges = [
                (a, b)
                for a in cells
                for b in cells
                if abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1 and rng.random() < 0.72
            ]
            terrain = published(graph(cells, edges))
            for origin in rng.sample(cells, 15) + [(-1, 1, 0)]:
                try:
                    expected = geometry._compute_encounter_component(terrain, origin)
                except ValueError as error:
                    with self.assertRaisesRegex(ValueError, str(error)):
                        native.component(terrain, origin)
                else:
                    self.assertEqual(native.component(terrain, origin), expected)
        self.assertLessEqual(len(native._packed), 4)

    def test_dense_selection_reuses_native_cells_and_rejects_truncated_results(self):
        cells = [(x, 0, -1) for x in range(4)]
        a, b, c, d = cells
        edges = [(a, b), (b, a), (b, c), (c, b), (c, d)]
        terrain = published(graph(cells, edges))
        digest, _ = terrain._encounter_source
        packed = native._packed[terrain.map_id, digest]
        for origin, mode, count in ((a, 3, 3), (d, 0, 1)):
            result = native.kernel_call(
                111, buffers=(digest, packed), integers=(terrain.map_id, *origin)
            )
            self.assertEqual(native._RESULT.unpack_from(result), (mode, count, 0))
            self.assertEqual(len(result), native._RESULT.size + native._CELL.size)
            for invalid in (
                result[: -native._CELL.size],
                result[:-1],
                result + result[-native._CELL.size :],
                bytes([7]) + result[1:],
            ):
                with patch.object(native, "kernel_call", return_value=invalid):
                    self.assertIsNone(native.component(terrain, origin))
        selected, _ = native.component(terrain, a)
        self.assertEqual(selected, {a, b, c})
        originals = {point: point for point in terrain.cells}
        for point in selected:
            self.assertIs(point, originals[point])
        full = published(graph(cells, edges + [(d, c)]))
        self.assertIs(native.component(full, a)[0], full.cells)

    def test_modified_unpublished_and_same_map_graphs_remain_isolated(self):
        a, b = (0, 0, 0), (1, 0, 0)
        first = graph([a, b], [(a, b), (b, a)])
        second = graph([a, b], [(a, b)])
        terrain, other = published(first), published(second)
        self.assertEqual(native.component(terrain, a)[0], {a, b})
        self.assertEqual(native.component(other, a)[0], {a})
        changed = geometry.with_toggled_edges(terrain, {(b, a)})
        with patch.object(native, "kernel_call", side_effect=AssertionError):
            for data in (
                second,
                geometry.prepare_geometry(second),
                changed,
                replace(changed),
            ):
                self.assertEqual(geometry.encounter_component(data, a)[0], {a})
            self.assertIsNone(replace(terrain)._encounter_source)

    def test_legacy_artifact_uses_only_the_exact_resident_document(self):
        a, b = (0, 0, 0), (1, 0, 0)
        raw = encode(graph([a, b], [(a, b), (b, a)], 884))
        with TemporaryDirectory() as directory, patch.object(
            native, "kernel_call", return_value=None
        ):
            artifact = prepared_geometry.build_artifact(
                directory, map_id=884, revision="legacy", geometry_raw=raw
            )
            self.assertIsNone(artifact.encounter)
        with patch.object(
            prepared_geometry, "published_artifact", return_value=artifact
        ):
            terrain = geometry._load_geometry(884)
        engine = get_spatial()
        engine.call("geometry.load", map_id=884, raw=raw.decode(), authority="live")
        with patch.object(
            geometry.protocol_catalog, "read_bytes", side_effect=AssertionError
        ):
            self.assertEqual(native.component(terrain, a)[0], {a, b})
            self.assertEqual(
                engine.call_binary(110, buffers=(bytes(32),), integers=(884,)), b""
            )

    def test_sidecar_is_optional_and_malformed_native_results_fall_back(self):
        a, b = (0, 0, 0), (1, 0, 0)
        raw = encode(graph([a, b], [(a, b), (b, a)], 907))
        with TemporaryDirectory() as directory:
            artifact = prepared_geometry.build_artifact(
                directory, map_id=907, revision="sidecar", geometry_raw=raw
            )
            path, checksum = artifact.encounter
            packed = path.read_bytes()
            self.assertEqual(sha256(packed).hexdigest(), checksum)
            with patch.object(
                prepared_geometry, "published_artifact", return_value=artifact
            ):
                terrain = geometry._load_geometry(907)
            with patch.object(native, "pack", side_effect=AssertionError):
                self.assertEqual(native.component(terrain, a)[0], {a, b})
            for response in (None, b"", b"\x01", b"\xff" * 32):
                with patch.object(native, "kernel_call", return_value=response):
                    self.assertEqual(
                        geometry.encounter_component(terrain, a, memoize=False)[0],
                        {a, b},
                    )
            self.clear()
            path.write_bytes(packed[:-1] + bytes([packed[-1] ^ 1]))
            with patch.object(native, "pack", return_value=None):
                self.assertIsNone(native.component(terrain, a))
                self.assertEqual(geometry.encounter_component(terrain, a)[0], {a, b})

    def test_binary_projection_rejects_corruption_and_wrong_authority(self):
        a, b = (0, 0, 0), (1, 0, 0)
        raw = encode(graph([a, b], [(a, b)]))
        digest = sha256(raw).digest()
        call = get_spatial().call_binary
        packed = call(110, buffers=(digest, raw), integers=(777,))
        for key, body in (
            (bytes(32), packed),
            (digest, packed[:-1]),
            (digest, packed[:-4] + b"\xff" * 4),
        ):
            with self.assertRaises(NativeSpatialError):
                call(111, buffers=(key, body), integers=(777, *a))

    def test_disabled_kernel_and_invalid_forced_sources_leave_no_sidecar(self):
        a = (0, 0, 0)
        raw = encode(graph([a], []))
        with TemporaryDirectory() as directory:
            options = dict(map_id=777, geometry_raw=raw, revision="optional")
            with self.assertRaises(ValueError):
                prepared_geometry.build_artifact(directory, forced_raw=b"{}", **options)
            self.assertFalse(any(Path(directory).rglob("*.encounter")))
            with patch.object(native.spatial_native, "KERNELS_ENABLED", False):
                artifact = prepared_geometry.build_artifact(directory, **options)
                self.assertIsNone(artifact.encounter)
                with patch.object(
                    prepared_geometry, "published_artifact", return_value=artifact
                ):
                    terrain = geometry._load_geometry(777)
                self.assertIsNone(terrain._encounter_source)
                self.assertEqual(geometry.encounter_component(terrain, a), ({a}, set()))
