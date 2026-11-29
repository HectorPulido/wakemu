"""Regression coverage for the playable floor of Badgwitch's phase glyphs."""

import json
from pathlib import Path
import unittest


PROFILES = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server"
    / "maps"
    / "owned_story_profiles"
)


def configuration(version):
    path = PROFILES / f"native-dungeon-126-badgwitch-v{version}.configuration.json"
    return json.loads(path.read_bytes())


def cardinal_targets(cell, distance):
    x, y, z = cell
    return {
        (x - distance, y, z),
        (x + distance, y, z),
        (x, y - distance, z),
        (x, y + distance, z),
    }


class BadgwitchPhaseRegionTests(unittest.TestCase):
    def test_each_boss_position_has_floor_for_each_native_glyph_band(self):
        old, new = configuration(7), configuration(8)
        old_room, new_room = (row["topology"]["rooms"][1] for row in (old, new))
        previous_cells = set(map(tuple, old_room["encounter_region"]["cells"]))
        cells = set(map(tuple, new_room["encounter_region"]["cells"]))

        self.assertEqual(new["compiled_plan"], old["compiled_plan"])
        self.assertTrue(previous_cells <= cells <= set(map(tuple, new_room["cells"])))

        for anchor in ((-3, -52, 0), (-6, -51, 0)):
            self.assertIn(anchor, previous_cells)
            self.assertFalse(cardinal_targets(anchor, 7) & previous_cells)
            self.assertTrue(cardinal_targets(anchor, 7) & cells)

        for cell in cells:
            for distance in (1, 4, 7):
                with self.subTest(cell=cell, distance=distance):
                    self.assertTrue(cardinal_targets(cell, distance) & cells)

    def test_both_recorded_approaches_reach_the_second_outer_glyph(self):
        old, new = configuration(8), configuration(9)
        previous, current = (row["topology"]["rooms"][1] for row in (old, new))
        before = set(map(tuple, previous["encounter_region"]["cells"]))
        after = set(map(tuple, current["encounter_region"]["cells"]))
        edges = {
            (tuple(origin), tuple(target))
            for origin, target in new["topology"]["exploration_geometry"]["edges"]
        }
        glyph = (0, -58, 0)
        approaches = (
            (
                (-3, -56, 0),
                (-3, -57, 0),
                (-3, -58, 0),
                (-2, -58, 0),
                (-1, -58, 0),
                glyph,
            ),
            (
                (1, -54, 0),
                (0, -54, 0),
                (0, -55, 0),
                (0, -56, 0),
                (0, -57, 0),
                glyph,
            ),
        )

        self.assertEqual(old["compiled_plan"], new["compiled_plan"])
        self.assertTrue(before < after <= set(map(tuple, current["cells"])))
        self.assertNotIn(glyph, before)
        self.assertIn(glyph, cardinal_targets((0, -51, 0), 7))
        for route in approaches:
            self.assertTrue(set(route) <= after)
            self.assertTrue(set(zip(route, route[1:])) <= edges)
