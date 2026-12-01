"""Public NPC walks respect native exploration clearance on Wabbit Island."""

import unittest

from wakfu_server.actor_approach import approach_path
from wakfu_server.combat_geometry import prepare_geometry
from wakfu_server.combat_terrain import map_geometry
from wakfu_server.npc_approach_target import (
    approach_cells,
    exploration_approach_cells,
    exploration_geometry,
)


MAP = 1384
START = (-54, -51, 6)
ACTOR = (-57, -50, 6)
BLOCKED = ((-55, -50, 6), (-56, -50, 6))
ROW = dict(map_id=MAP, instance_id=0, interaction_range=1, **dict(zip("xyz", ACTOR)))


class NpcExplorationGeometryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.geometry, cls.exact = exploration_geometry(MAP)

    def test_native_clearance_disallows_entry_into_the_low_ceilings(self):
        self.assertTrue(self.exact)
        for point in BLOCKED:
            with self.subTest(point=point):
                self.assertIn(point, self.geometry.cells)
                self.assertEqual(self.geometry.incoming.get(point, ()), ())

    def test_wabbit_actor_approach_detours_around_blocked_landings(self):
        coarse = prepare_geometry(map_geometry(MAP))
        coarse_goals = approach_cells(coarse, ROW)
        previous_path = approach_path(coarse, START, coarse_goals.__contains__)
        self.assertEqual(previous_path[-2:], BLOCKED)

        exact_goals = exploration_approach_cells(self.geometry, ROW)
        self.assertTrue(exact_goals.isdisjoint(BLOCKED))
        path = approach_path(self.geometry, START, exact_goals.__contains__)
        self.assertEqual(path[-1], (-57, -51, 6))
        self.assertGreater(len(path), len(previous_path))
        self.assertTrue(set(path).isdisjoint(BLOCKED))
        self.assertTrue(all(point[2] == 6 for point in path))

    def test_character_already_on_the_low_ceiling_tile_can_walk_out(self):
        stranded = BLOCKED[-1]
        exact_goals = exploration_approach_cells(self.geometry, ROW)
        path = approach_path(self.geometry, stranded, exact_goals.__contains__)
        self.assertEqual(path, (stranded, ACTOR))

    def test_astrub_hunters_can_be_reached_from_the_ground_corridor(self):
        from wakfu_server import quest_npc

        placement = next(
            item
            for item in quest_npc._reviewed_source()["placements"]
            if item["row"]["actor_id"] == -2251799934978332
        )
        geometry, exact = exploration_geometry(527)
        self.assertTrue(exact)
        row = dict(placement["row"], **placement["interaction_anchor"])
        self.assertFalse(exploration_approach_cells(geometry, dict(row, x=-90)))
        goals = exploration_approach_cells(geometry, row)
        path = approach_path(geometry, (-82, -43, 0), goals.__contains__)
        self.assertEqual(path[-1], (-85, -44, 0))

    def test_misty_factory_approach_avoids_the_illegal_first_step(self):
        from wakfu_server import generic_transports

        source = generic_transports.source(1401, 34980)
        goals = {
            tuple(point[key] for key in "xyz") for point in source["approach_positions"]
        }
        geometry, exact = exploration_geometry(1401)
        self.assertTrue(exact)
        start = (-32, -287, 16)
        coarse = prepare_geometry(map_geometry(1401))
        self.assertEqual(
            approach_path(coarse, start, goals.__contains__)[1], (-33, -287, 16)
        )
        path = approach_path(geometry, start, goals.__contains__)
        self.assertEqual(path[1:3], ((-32, -286, 16), (-33, -286, 16)))
        self.assertIn(path[-1], goals)
