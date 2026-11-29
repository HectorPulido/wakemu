"""Verify the Ogrest scene supplies the original Turquoise selector input."""

import os
from types import SimpleNamespace
import unittest

from wakfu_server.combat_effect_area_queries import specific_area_count
from wakfu_server.combat_environment_glyphs import (
    ensure_environment_glyphs,
    prepare_environment_glyphs,
)
from wakfu_server.combat_global_pv_collections import initialize_global_pv_collections
from wakfu_server.combat_ogrest_scene_layout import reconstructed_ogrest_scene


class OgrestTurquoiseSceneTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("WAKFU_DATABASE_URL"), "Installed catalog required")
    def test_native_marker_query_sees_five_free_cells_and_preserves_artifacts(self):
        from wakfu_server.combat_geometry import published_geometry

        scene = reconstructed_ogrest_scene(published_geometry(1156))
        fight = SimpleNamespace(
            actors={}, walkable=set(scene["cells"]), native_effect_areas={}
        )
        declarations = list(scene["native_initial_glyphs"])
        arena = {**scene, "native_initial_glyphs": declarations}
        initialize_global_pv_collections(fight, ())
        prepare_environment_glyphs(fight, arena, 1000)
        ensure_environment_glyphs(fight)
        constructors = fight.native_environment_glyph_constructors

        self.assertEqual(
            [row["reference"] for row in constructors[:10]], list(range(1213, 1223))
        )
        markers = {
            tuple(row["cell"]) for row in constructors if row["reference"] == 1250
        }
        self.assertEqual(len(markers), 5)
        self.assertTrue(markers.isdisjoint(scene["party_placement_cells"]))
        self.assertTrue(markers.isdisjoint(scene["boss_footprint"]))
        for cell in markers:
            self.assertEqual(
                specific_area_count(
                    fight,
                    source_id=-1,
                    center=cell,
                    area_reference=1250,
                    minimum=0,
                    maximum=0,
                ),
                1,
            )
