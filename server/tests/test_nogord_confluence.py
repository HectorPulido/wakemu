"""Native Confluence movement and the paid hit at Nogord's first HP gate."""
from unittest.mock import patch

from postgres_case import PostgresCase


class NogordConfluenceTests(PostgresCase):
    def test_central_glyph_authorizes_an_owned_hit_at_the_first_floor(self):
        from native_paid_party_fixture import (
            NativePartyBuild,
            native_paid_party_fixture,
        )
        from native_recorded_instance_fixture import original_bootstrap_publication
        from native_supreme_paid_component_runtime import PaidComponentRuntime
        from wakfu_server import combat_encounter_roles as roles
        from wakfu_server.combat_geometry import published_geometry
        from wakfu_server.combat_hp_raw import set_hp_raw_current
        from wakfu_server.combat_supreme_scene_policies import resolve_supreme_scene

        center = (-6, 0, 2)
        approach = (-6, 1, 2)
        build = NativePartyBuild(9, 230, (4813,), ((1, 57),))
        self.enterContext(patch.object(roles, "_database", return_value=self.store))
        with original_bootstrap_publication():
            scene = resolve_supreme_scene(3433, published_geometry(1092))
            # Stage the owner's turn one step from the glyph at the existing
            # 80% floor. The movement, glyph, paid hit and boss turn are real.
            scene.update(reference=3433, level=200, anchor=approach)
            scene["party_placement_cells"] = (approach,)
            fight, characters, monsters, decks, *_ = native_paid_party_fixture(
                self.store,
                scene,
                (build,),
                (approach,),
                name_prefix="nogord-bow",
                encounter_layout=scene,
                production_scene=True,
            )
            owner = next(iter(characters))
            self.assertEqual(
                (fight.actors[owner].team, fight.actors[-200].team), (1, 0)
            )
            self.assertTrue(
                any(
                    row["reference"] == 1141 and tuple(row["cell"]) == center
                    for row in fight.native_effect_areas.values()
                )
            )
            fight.turn_index = fight.order.index(owner)
            fight._begin_turn(record_event=False)
            boss = fight.actors[-200]
            set_hp_raw_current(boss, boss.max_hp // 2)
            self.assertEqual(boss.hp, 476000)

            runtime = PaidComponentRuntime(
                fight, characters, monsters, decks, map_id=1092
            )
            runtime.runtime.turn_started(arm_deadline=False)
            self.assertTrue(runtime.player_move_prefix(owner, (center,)))
            actor = runtime.fight.actors[owner]
            self.assertEqual((actor.position, actor.mp), (center, 0))
            self.assertIn(
                4522, {state.reference for state in actor.state_ledger.entries}
            )
            cast = runtime.cast(owner, 4813, -200, aim_cell=(-16, 0, 0))
            self.assertEqual(cast["before"]["ap"] - cast["after"]["ap"], 2)
            runtime.advance()
            boss = runtime.fight.actors[-200]
            self.assertIn(
                (4502, 2), {(s.reference, s.level) for s in boss.state_ledger.entries}
            )
            self.assertEqual(boss.effect_minima[1], 297500)
