"""Parity and admission checks for the shared ecology aggregation kernel."""

from collections import Counter
import struct
import unittest
from unittest.mock import patch

from wakfu_server import ecology_population, ecology_population_kernel as kernel
from wakfu_server import spatial_native


class PopulationKernelTests(unittest.TestCase):
    def test_binary_batch_matches_python_order_counts_and_signed_ids(self):
        rows = [7, 1, -(1 << 63), 2, 0, 4, 7, 1, 4, 7, 0, (1 << 63) - 1]
        rows *= kernel.MAX_ROWS // 4
        expected = {}
        with patch.object(spatial_native, "KERNELS_ENABLED", False):
            kernel.accumulate(expected, rows)
        with patch.object(spatial_native, "KERNELS_ENABLED", True):
            result = kernel._native_counts(rows)
            self.assertIsNotNone(result)
            actual = {}
            kernel.accumulate(actual, rows)
        self.assertEqual(actual, expected)
        self.assertEqual(list(actual), [7, 2])
        self.assertEqual(list(actual[7]["monster"]), [-(1 << 63), 4])
        self.assertIsInstance(actual[2]["monster"], Counter)
        self.assertEqual(actual[2]["monster"][1000], 0)
        self.assertEqual(actual[7]["plant"][(1 << 63) - 1], kernel.MAX_ROWS // 4)

    def test_small_and_unrepresentable_batches_keep_original_python_keys(self):
        with patch.object(spatial_native, "kernel_call", side_effect=AssertionError):
            for family, size in [(9, 1), (True, 512), (1 << 80, 512), ("foo", 512)]:
                with self.subTest(family=family):
                    result = {}
                    kernel.accumulate(result, [1, 0, family] * size)
                    counts = result[1]["plant"]
                    self.assertEqual(counts[family], size)
                    self.assertIs(type(next(iter(counts))), type(family))

    def test_incomplete_or_malformed_reply_never_partially_adds_counts(self):
        size = kernel._MINIMUM_ROWS
        rows = [8, 0, 3, 8, 1, 4] * (size // 2)
        cases = (
            None,
            b"",
            b"truncated",
            struct.pack("<II", 0, size - 1),
            struct.pack("<IIII", 0, size // 2, size, size // 2),
            struct.pack("<IIII", 0, size // 2, 2, size // 2),
            struct.pack("<IIII", 0, 0, 1, size),
        )
        with patch.object(spatial_native, "KERNELS_ENABLED", True):
            for data in cases:
                with self.subTest(data=data), patch.object(
                    spatial_native, "kernel_call", return_value=data
                ) as call:
                    result = {8: {"plant": Counter({3: 1}), "monster": Counter()}}
                    kernel.accumulate(result, rows)
                    call.assert_called_once()
                    self.assertEqual(result[8]["plant"], {3: size // 2 + 1})
                    self.assertEqual(result[8]["monster"], {4: size // 2})

    def test_snapshot_batches_only_admitted_rows_and_keeps_unresolved_order(self):
        size = kernel.MAX_ROWS + 3
        ordinary = [dict(id=-i, ref=1, x=i, y=0, z=0) for i in range(1, size + 1)]

        class DB:
            def execute(self, query, params):
                if "planted_resources" in query:
                    return [
                        dict(resource_uid=k, resource_reference=k, x=1, y=0, z=0)
                        for k in (1, 2, 3)
                    ]
                return [
                    dict(group_id=1, members=ordinary),
                    dict(group_id=2, members=[dict(id=-8, ref=8, x=8, y=0, z=0)]),
                ]

        def locate(map_id, x, y, z):
            return {"region_id": {5: -1, 7: 0, 11: None}.get(x, 92)}

        definitions = {k: dict(monster_resource=k == 2, family_id=8) for k in (1, 2, 3)}
        with patch.object(ecology_population, "RESOURCES", definitions), patch.object(
            ecology_population, "is_fixed_resource", side_effect=lambda ref: ref == 3
        ), patch.object(
            ecology_population, "reference", return_value={"family_id": 8}
        ), patch.object(
            ecology_population, "quest_source_groups", return_value={(55, 0, 2)}
        ), patch.object(
            ecology_population, "accumulate", wraps=kernel.accumulate
        ) as batches:
            result = ecology_population.snapshot(
                DB(), 55, 0, locate=locate, exclude_unassigned=True
            )
        self.assertEqual(batches.call_count, 2)
        self.assertFalse(result["complete"])
        self.assertEqual(result["unresolved"], [("monster", -7), ("monster", -11)])
        self.assertEqual(
            result["regions"], {92: {"plant": {8: 1}, "monster": {8: kernel.MAX_ROWS}}}
        )


if __name__ == "__main__":
    unittest.main()
