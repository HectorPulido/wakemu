"""Native area batches must match actor membership, including diagonal facing."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from wakfu_server import combat_effect_targets as targets
from wakfu_server import native_catalog, spatial_native
from wakfu_server.combat_effect_area_targets import NativeAreaTarget
from wakfu_server.combat_state import Actor
from wakfu_server.combat_static_catalogs import ImmutableCatalog


class CombatAreaBatchTests(unittest.TestCase):
    def setUp(self):
        self.caster = Actor(1, 0, (0, 0, 0), 10, 1, 1, 1, 1, physical_radius=0)
        self.effect = dict(area_class="anI", area_native="t-0-2")

    def select(self, actors, **kwargs):
        return targets.select_effect_targets(
            self.effect,
            self.caster,
            self.caster.position,
            actors,
            relations={"enemy"},
            native_radius=True,
            **kwargs,
        )

    @patch.object(spatial_native, "KERNELS_ENABLED", True)
    def test_unavailable_or_invalid_kernel_keeps_policy_and_python_validation(self):
        actor = Actor(2, 1, (1, -1, 9), 10, 1, 1, 1, 1, physical_radius=0)
        outside = Actor(3, 1, (2, -2, 0), 10, 1, 1, 1, 1, physical_radius=0)
        population = (self.caster, outside, actor, actor) * 8
        for invalid in (None, b"", b"\x02" * len(population)):
            with patch.object(
                spatial_native, "kernel_call", return_value=invalid
            ) as call:
                self.assertEqual(self.select(population), (actor, actor) * 8)
                call.assert_called_once()
        with patch.object(spatial_native, "kernel_call") as call:
            with patch.object(spatial_native, "KERNELS_ENABLED", False):
                self.assertEqual(self.select(population), (actor, actor) * 8)
            self.assertEqual(self.select((actor,)), (actor,))
            self.assertEqual(self.select(population, available=lambda a: False), ())
            actor.physical_radius = 128
            actor.hp = 0
            self.assertEqual(self.select(population), ())
            actor.hp = 10
            with self.assertRaisesRegex(ValueError, "signed-byte physical radius"):
                self.select(population)
            call.assert_not_called()

    def test_kernel_matches_original_area_membership_fixtures(self):
        if (
            spatial_native.kernel_call(120, buffers=(b"", b""), integers=(0, 0, 1, 0))
            is None
        ):
            self.skipTest("Combat area kernel unavailable")
        rows = json.loads(
            native_catalog.read_text(
                Path(__file__).parents[1] / "protocol/native-oriented-area-fixture.json"
            )
        )
        grid = [(x, y) for x in range(-6, 7) for y in range(-6, 7)]
        with patch.object(
            targets, "native_area_contains", wraps=targets.native_area_contains
        ) as scalar:
            # A substituted reader must keep the original per-actor calls.
            self.select((self.caster,) * 24)
            self.assertEqual(scalar.call_count, 24)

        native = spatial_native.kernel_call

        def require_kernel(*args, **kwargs):
            result = native(*args, **kwargs)
            self.assertIsInstance(result, bytes)
            self.assertEqual(len(result), len(grid))
            self.assertFalse(result.strip(b"\x00\x01"))
            return result

        with patch.object(
            spatial_native, "kernel_call", side_effect=require_kernel
        ) as call:
            for row in rows:
                effect = dict(area_class=row["class"], area_native=row["native"])
                if row["class"] in ("anE", "anJ"):
                    effect["native_area_points"] = row["native_area_points"]
                self.effect = ImmutableCatalog(effect)
                self.caster.direction = row["fallback_direction"] or 0
                reference = tuple(-value for value in row["vector"])
                for radius, expected in {
                    "0": row["membership"],
                    **row["radius_memberships"],
                }.items():
                    actors = tuple(
                        NativeAreaTarget(i + 2, (x, y, -99), 1, 1, int(radius))
                        for i, (x, y) in enumerate(grid)
                    )
                    call.reset_mock()
                    selected = self.select(actors, orientation=reference)
                    call.assert_called_once()
                    cells = set(map(tuple, expected))
                    self.assertEqual(
                        [actor.position[:2] for actor in selected],
                        [cell for cell in grid if cell in cells],
                    )

    def test_native_selector_keeps_corpse_policy_and_live_radius(self):
        actor = Actor(2, 1, (2, 0, 9), 10, 1, 1, 1, 1, physical_radius=1)
        actor.hp = 0
        actors = (self.caster, actor) * 40
        contexts = {
            a.id: dict(bEe=True, is_Qq=False, is_eGj=False, is_eHH=False)
            for a in actors
        }
        self.effect = dict(
            area_class="anu",
            area_native="circle-1",
            native_target_selector={"class": "fcE", "mask": 1},
        )

        def selected():
            return targets.select_native_effect_targets(
                self.effect,
                self.caster,
                self.caster.position,
                actors,
                native_context=contexts,
            )

        with patch.object(
            spatial_native, "kernel_call", wraps=spatial_native.kernel_call
        ) as call:
            self.assertEqual(selected(), actors)
            actor.physical_radius = -128
            self.assertEqual(selected(), (self.caster,) * 40)
            if not spatial_native.KERNELS_ENABLED:
                call.assert_not_called()
                return
            self.assertEqual(call.call_count, 2)
            self.assertNotEqual(
                call.call_args_list[0].kwargs["buffers"][1],
                call.call_args_list[1].kwargs["buffers"][1],
            )
