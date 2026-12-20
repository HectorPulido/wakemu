"""Regional pressure affects only automatic births, with no species quotas."""

import unittest
from unittest.mock import patch

from wakfu_server import monster_reproduction as reproduction


class MonsterDensityTests(unittest.TestCase):
    def test_soft_curve_preserves_room_and_never_hard_caps_at_wish(self):
        factor = reproduction.density_factor
        self.assertEqual(factor(60, 80), 1)
        self.assertGreater(factor(70, 80), factor(80, 80))
        self.assertGreater(factor(80, 80), factor(685, 80))
        self.assertGreater(factor(685, 80), 0)
        self.assertLess(factor(80, 80), 0.002)
        self.assertLess(factor(685, 80), 1e-10)

    def test_region_and_family_counts_include_reservations_but_ignore_hunts(self):
        from wakfu_server.monsters import REFERENCES

        family = REFERENCES[5455]["family_id"]
        parent = dict(ref=5455, x=1, y=0)
        sibling = dict(ref=5456, x=1, y=0)
        self.assertEqual(REFERENCES[5456]["family_id"], family)
        others = dict(ref=4, x=1, y=0)
        roster = [
            dict(members=[parent] * 6),
            dict(members=[dict(parent, x=2)] * 40),
            dict(members=[parent] * 25, public_hunt=True),
        ]
        capacity = dict(groups=roster, reservations=[], members=71)
        targets = (100, {family: (3, 8)})

        def pressure():
            return reproduction._automatic_birth_factor(1, (1, 0, 0), family, capacity)

        with patch.object(
            reproduction, "_density_targets", return_value=targets
        ), patch(
            "wakfu_server.territory_cells.region_at", side_effect=lambda m, x, y: x
        ):
            self.assertEqual(pressure(), 1)
            capacity["reservations"].append(dict(members=[sibling] * 2))
            capacity["members"] += 2
            self.assertAlmostEqual(pressure(), reproduction.density_factor(8, 8))
            # An abundant unrelated family must not prevent recovery below
            # the original family minimum. Once met, regional pressure applies.
            roster[0]["members"] = [others] * 100
            capacity["members"] += 94
            self.assertEqual(pressure(), 1)
            roster[0]["members"].append(parent)
            capacity["members"] += 1
            self.assertAlmostEqual(pressure(), reproduction.density_factor(103, 100))
