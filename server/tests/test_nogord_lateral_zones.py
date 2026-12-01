import unittest
from types import SimpleNamespace
from unittest.mock import patch

from wakfu_server import native_catalog
from wakfu_server.combat_effect_area import native_effect_areas
from wakfu_server.combat_encounter_glyph_bootstrap import (
    glyph_row,
    prepare_declared_glyphs,
)
from wakfu_server.combat_geometry import prepare_geometry, published_geometry
from wakfu_server.combat_nogord_lateral_zones import lateral_zone_records
from wakfu_server.paths import DATA_ROOT
from wakfu_server.combat_supreme_scene_policies import resolve_supreme_scene


class NogordLateralZonesTests(unittest.TestCase):
    def test_four_native_7x7_zone_records_match_the_arena_diagram(self):
        native = prepare_geometry(published_geometry(1092))
        records = lateral_zone_records(native, center=(-6, 0, 2))
        scene = resolve_supreme_scene(3433, native)
        self.assertEqual(len(scene["native_initial_glyphs"]), 9)
        self.assertEqual(
            [row["reference"] for row in scene["native_initial_glyphs"]],
            [1141, 1142, 1154, 1143, 1156, 1144, 1157, 1145, 1155],
        )
        rune_cells = {
            tuple(row["cell"])
            for row in scene["native_initial_glyphs"]
            if row["reference"] in (1154, 1155, 1156, 1157)
        }
        self.assertTrue(rune_cells.isdisjoint(scene["party_placement_cells"]))
        self.assertTrue(rune_cells.isdisjoint(scene["boss_footprint"]))

        self.assertEqual(
            records,
            (
                {"reference": 1142, "cell": (-10, 4, 0), "level": 0},
                {"reference": 1154, "cell": (-10, 4, 0), "level": 0},
                {"reference": 1143, "cell": (-2, 4, 0), "level": 0},
                {"reference": 1156, "cell": (-2, 4, 0), "level": 0},
                {"reference": 1144, "cell": (-2, -4, 0), "level": 0},
                {"reference": 1157, "cell": (-2, -4, 0), "level": 0},
                {"reference": 1145, "cell": (-10, -4, 0), "level": 0},
                {"reference": 1155, "cell": (-10, -4, 0), "level": 0},
            ),
        )
        areas = native_effect_areas()
        effects = native_catalog.load(DATA_ROOT / "native-area-effect-trees.json")[
            "effects"
        ]
        expected_radiance_states = {1154: 4531, 1155: 4532, 1156: 4533, 1157: 4534}
        footprints = []
        for row in records:
            self.assertIn(row["cell"], native.cells)
            definition = areas[str(row["reference"])]
            constructed = glyph_row(
                {
                    "uid": 99,
                    **row,
                    "policy": "test",
                    "authority": "test",
                    "source": "native test fixture",
                },
                definition,
            )
            if row["reference"] in (1142, 1143, 1144, 1145):
                self.assertEqual(len(constructed["native_cells_xy"]), 49)
                footprints.append(set(constructed["native_cells_xy"]))
            else:
                self.assertEqual(constructed["native_cells_xy"], (row["cell"][:2],))
                root = effects[str(areas[str(row["reference"])]["effect_ids"][0])]
                self.assertEqual(root["effect_class"], 304)
                self.assertEqual(
                    root["parameters"][0], expected_radiance_states[row["reference"]]
                )
        self.assertEqual(len(set().union(*footprints)), 196)
        self.assertEqual(sum(map(len, footprints)), 196)
        self.assertTrue(all((-6, 0) not in footprint for footprint in footprints))

    def test_declared_zone_and_rayonnement_constructors_can_share_the_rune_cell(self):
        native = prepare_geometry(published_geometry(1092))
        records = lateral_zone_records(native, center=(-6, 0, 2))
        areas = native_effect_areas()
        declarations = [{"reference": 1141, "cell": (-6, 0, 2), "level": 0}, *records]
        fight = SimpleNamespace(
            actors={},
            walkable=set(native.cells),
            native_border_cells=set(),
            native_effect_areas={},
            native_environment_glyphs_installed=False,
            native_encounter_scene_layout={
                "party_placement_cells": (),
                "boss_footprint": (),
            },
        )
        arena = {
            "native_initial_glyphs": declarations,
            "native_initial_glyph_policy": "wakemu.nogord.elemental-confluence.v1",
            "native_initial_glyph_authority": "Methodwakfu arena reconstruction",
        }
        roles = SimpleNamespace(player_team=0, npc_team=1)
        with patch(
            "wakfu_server.combat_encounter_roles.assigned_roles", return_value=roles
        ), patch(
            "wakfu_server.combat_environment_participant_footprints.verified_participant_cells",
            return_value=set(),
        ):
            prepared = prepare_declared_glyphs(fight, arena, 10_000, areas)
        self.assertEqual(len(prepared), 9)
        self.assertEqual(
            sum(
                len(glyph_row(row, areas[str(row["reference"])])["native_cells_xy"])
                for row in prepared
            ),
            201,
        )

    def test_zone_records_reject_another_map_or_central_cell(self):
        native = prepare_geometry(published_geometry(1092))
        with self.assertRaises(ValueError):
            lateral_zone_records(native, center=(0, 0, 0))
        with self.assertRaises(ValueError):
            lateral_zone_records(
                prepare_geometry(published_geometry(1229)), center=(-6, 0, 2)
            )


if __name__ == "__main__":
    unittest.main()
