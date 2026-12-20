"""Native order-trial ingredient markers in placement and rebuilt myK."""

from types import SimpleNamespace
import struct
import unittest

from wakfu_server import combat_encounter_glyph_bootstrap as bootstrap
from wakfu_server.combat_effect_area import native_effect_areas
from wakfu_server.combat_environment_glyphs import environment_sections


class OrderTrialBarrelVisibilityTests(unittest.TestCase):
    def test_idle_frames_preserve_neutral_obstacles_and_other_scenes(self):
        for slot, (ref, x, asset) in enumerate(
            ((769, -3, "8423"), (770, -1, "8421"), (771, 1, "8422")), 1
        ):
            with self.subTest(ref=ref):
                definition = native_effect_areas()[str(ref)]
                self.assertEqual(definition["visual"][0], asset)
                cell = (x, -5, 0)
                source = dict(
                    uid=100 + slot,
                    cell=cell,
                    reference=ref,
                    level=0,
                    source=bootstrap.constructor_source(definition),
                    policy="wakemu.reviewed-native-order-layout-v1",
                    authority="reviewed",
                )
                fight = SimpleNamespace(
                    actors={7: object()},
                    walkable={cell},
                    native_environment_glyph_constructors=(source,),
                    native_effect_areas={},
                )

                def expected(facing, obstacle):
                    return struct.pack(
                        ">qqiihqhib", ref, source["uid"], *cell, 0, 0, facing, obstacle
                    )

                self.assertEqual(
                    environment_sections(fight, viewer_id=7), [expected(5, -1)]
                )
                row = bootstrap.glyph_row(source, definition)
                row["native_obstacle_id"] = slot
                row["native_obstacle_source"] = "QI.f(QK)"
                fight.native_effect_areas[source["uid"]] = row
                fight.native_environment_glyphs_installed = True
                for viewer in (7, None):
                    self.assertEqual(
                        environment_sections(fight, viewer_id=viewer),
                        [expected(5, slot)],
                    )
                self.assertEqual(row["direction"], -1)
                self.assertIsNone(row["owner_id"])
                self.assertEqual(
                    bootstrap.environment_section(
                        dict(source, policy="wakemu.other"),
                        cell=cell,
                        visual_owner=0,
                        row=row,
                    ),
                    expected(-1, slot),
                )
                fight.native_effect_areas.clear()
                self.assertEqual(environment_sections(fight), [])
