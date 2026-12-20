"""Relocated fights stay on nearby native ground around long obstacles."""

import unittest
from unittest.mock import MagicMock

from wakfu_server.combat_arena_selection import compact_encounter
from wakfu_server.combat_geometry import prepare_geometry, reachable


class CombatArenaLocalityTests(unittest.TestCase):
    def test_expanded_wild_formations_reuse_the_original_safe_arena(self):
        from wakfu_server.combat_terrain import local_arena

        cases = (
            (
                0,
                (85, -82, -60),
                [(86, -81, -60), (85, -81, -60), (86, -82, -60)],
                [20, 18, 22],
            ),
            (
                6,
                (132, -10, -60),
                [(135, -11, -60), (134, -11, -60), (133, -10, -60), (134, -7, -60)],
                [21, 19, 19, 21],
            ),
        )
        for seed, origin, members, old_distances in cases:
            with self.subTest(origin=origin):

                def build(guard):
                    return local_arena(
                        1135,
                        1830,
                        origin,
                        members,
                        variation_seed=seed,
                        automatic_cell_budget=1500,
                        ordinary_npc_placement=True,
                        ordinary_generated_placement=True,
                        wild_origin=guard,
                    )

                def distances(arena):
                    return [
                        abs(x - origin[0]) + abs(y - origin[1])
                        for _, (x, y, z) in arena["participant_positions"]
                    ]

                original = build(None)
                self.assertEqual(distances(original), old_distances)
                updated = build(lambda: True)
                self.assertLessEqual(max(distances(updated)), 12)
                for field in (
                    "validated_cells",
                    "valid_edges",
                    "native_border_cells",
                    "native_ordinary_point_placement",
                    "native_los_gap_surfaces",
                ):
                    self.assertEqual(updated[field], original[field])
                self.assertEqual(
                    updated["placement_cells"][0], original["placement_cells"][0]
                )
                self.assertEqual(len(updated["placement_cells"][1]), 12)
                sources, destinations = zip(*updated["participant_positions"])
                self.assertEqual(list(sources), members)
                self.assertEqual(len(set(destinations)), len(members))
                self.assertLessEqual(set(destinations), updated["placement_cells"][1])
                self.assertLessEqual(
                    set(destinations),
                    set(updated["native_ordinary_point_placement"]["npc_cells"]),
                )
                occupied = {origin, *destinations}
                self.assertFalse(occupied & updated["native_border_cells"])
                safe = updated["validated_cells"] - updated["native_border_cells"]
                for actor in occupied:
                    self.assertTrue(
                        any(
                            start == actor and end in safe - occupied
                            for start, end in updated["valid_edges"]
                        )
                    )
                # Reusing the compact crop for a non-wild group cannot inherit
                # the replacement formation from the preceding wild encounter.
                self.assertEqual(distances(build(lambda: False)), old_distances)

    def test_only_explicit_public_population_origins_qualify(self):
        from wakfu_server.combat_arena_policy import public_wild_group

        store = MagicMock()
        self.assertFalse(public_wild_group(store, (1135, 900, 1)))
        store.connection.assert_not_called()
        db = store.connection.return_value.__enter__.return_value
        for kind in (
            None,
            "legacy_current_fallback",
            "environmental_birth",
            "archmonster_birth",
            "genesis_scope",
            "reproduction_birth",
        ):
            db.execute.return_value.fetchone.return_value = (
                dict(source_kind=kind) if kind else None
            )
            self.assertEqual(
                public_wild_group(store, (1135, 0, 1)),
                kind in {"genesis_scope", "reproduction_birth"},
            )

    def test_narrow_walkway_does_not_expand_across_long_detour(self):
        cells = {(x, y, 0) for x in range(30) for y in range(3)}
        cells |= {(x, y, 0) for x in range(30) for y in range(5, 16)}
        cells |= {(29, y, 0) for y in range(3, 5)}
        edges = {
            (cell, (cell[0] + dx, cell[1] + dy, 0))
            for cell in cells
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))
            if (cell[0] + dx, cell[1] + dy, 0) in cells
        }
        geometry = prepare_geometry(dict(map_id=777, cells=cells, edges=edges))
        origin = (1, 1, 0)
        result = compact_encounter(
            geometry,
            origin,
            [(2, 6, 0), (3, 6, 0)],
            minimum_cells=36,
            minimum_dimensions=(6, 6),
            spread_opponents=True,
            automatic_cell_budget=1500,
        )
        self.assertEqual(len(result["cells"]), 36)
        self.assertTrue(all(cell[1] < 3 for cell in result["cells"]))
        self.assertTrue(result["edges"] <= edges)
        self.assertEqual(
            reachable(origin, result["cells"], geometry.outgoing), result["cells"]
        )
        self.assertEqual(
            reachable(origin, result["cells"], geometry.incoming), result["cells"]
        )
        self.assertTrue(
            all(
                destination in result["cells"]
                for _, destination in result["participant_positions"]
            )
        )
