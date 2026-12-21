"""Direct binary LOS parity and safety checks on published World geometry."""
import unittest
from unittest.mock import patch

from wakfu_server import combat_native_los_ray as ray, combat_los_kernel as kernel
from wakfu_server import spatial_native


class WorldLosKernelTests(unittest.TestCase):
    def test_placement_registers_only_a_sealed_map_and_live_queries_retry_a_miss(self):
        from wakfu_server import combat_input_observation as observation

        with patch.object(spatial_native, "KERNELS_ENABLED", False), patch.object(
            ray, "topology_columns"
        ) as read:
            ray.prewarm_topology(527)
            read.assert_not_called()
        with patch.object(spatial_native, "KERNELS_ENABLED", True), patch.object(
            kernel, "_register", side_effect=[None, 91]
        ) as register, patch.dict(kernel._handles, clear=True):
            marker = observation._active.set(object())
            try:
                ray.prewarm_topology(527)
                register.assert_not_called()
            finally:
                observation._active.reset(marker)
            with patch.object(ray, "topology_columns", return_value={}):
                ray.prewarm_topology(527)
                register.assert_not_called()
            ray.prewarm_topology(527)
            token = ray.sealed_generation(527)
            self.assertIsNotNone(token)
            self.assertNotIn(token, kernel._handles)
            with patch.object(spatial_native, "kernel_call", return_value=b"\x01"):
                answer = kernel.query(
                    token,
                    ray.topology_columns(527),
                    ray.ray_program(),
                    (1, 2, 3),
                    (2, 2, 3),
                )
            self.assertEqual(answer, (True, frozenset()))
            ray.prewarm_topology(527)
            self.assertEqual(register.call_count, 2)
            self.assertEqual(kernel._handles[token], 91)

    def test_long_ray_preserves_intermediate_columns_in_both_directions(self):
        columns = ray.topology_columns(527)
        program = ray.ray_program()
        token = ray.sealed_generation(527)
        self.assertIsNotNone(token)
        a, b = (-28, 106, 7), (-28, 146, 7)
        for start, end in ((a, b), (b, a), (a, a)):
            expected = ray._python_ray(columns, program, start, end)
            if start != end:
                self.assertGreater(len(expected[1]), 32)
            self.assertEqual(
                kernel.query(token, columns, program, start, end), expected
            )

    def test_unknown_program_and_incomplete_output_use_reference(self):
        self.assertIsNone(kernel._register({}, (("unsupported",),)))
        for raw in (None, b"", b"\x02", b"\x00\x01"):
            with patch.object(kernel, "_lookup", return_value=1), patch.object(
                spatial_native, "kernel_call", return_value=raw
            ):
                self.assertIsNone(kernel.query(object(), {}, (), (0, 0, 0), (1, 1, 0)))

    def test_distinct_publications_and_retired_handles(self):
        a, b = (0, 0, 0), (1, 1, 0)
        yes, no = (("constant", 1), ("ireturn",)), (("constant", 0), ("ireturn",))
        self.assertEqual(kernel.query(object(), {}, yes, a, b), (True, frozenset()))
        self.assertEqual(kernel.query(object(), {}, no, a, b), (False, frozenset()))
        token = object()
        with patch.object(
            spatial_native, "kernel_call", side_effect=[(99).to_bytes(8, "little"), b""]
        ):
            self.assertIsNone(kernel.query(token, {}, no, a, b))
        self.assertNotIn(token, kernel._handles)
