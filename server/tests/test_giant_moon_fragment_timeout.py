"""Intact Giant Moon fragments explode around their own cell at round end."""
import os
import unittest


@unittest.skipUnless(
    os.environ.get("WAKFU_NATIVE_TABLE_RUNTIME") == "1", "native catalog runtime"
)
class GiantMoonFragmentTimeoutTests(unittest.TestCase):
    def test_intact_fragment_hits_nearby_fighter_once(self):
        from tests.jondo_native_support_probe import build_fixture, _drain
        from tests.native_recorded_instance_fixture import (
            original_bootstrap_publication,
        )
        from wakfu_server.combat_obstacle_condition import footprint

        with original_bootstrap_publication():
            case = build_fixture(
                5114,
                88,
                map_id=1266,
                npc_position=(1, 3, 0),
                player_position=(1, 6, 0),
                allies=[(5111, 74, (3, 6, 0))],
            )
            _drain(case)
            case.advance()
            self.assertEqual(case.fight.current.id, 7)
            boss = case.fight.actors[-7]
            for x, y in footprint(boss.position, boss.physical_radius):
                try:
                    case.cast(7, 4775, -7, aim_cell=(x, y, 0))
                except ValueError:
                    continue
                break
            (fragment,) = case.fight.native_effect_areas.values()
            self.assertEqual(fragment["reference"], 1448)
            center = fragment["cell"]

            def distance(cell):
                return abs(cell[0] - center[0]) + abs(cell[1] - center[1])

            path = case.path_to(7, lambda cell: distance(cell) == 1)
            self.assertTrue(case.player_move_prefix(7, path))
            self.assertEqual(distance(case.fight.actors[7].position), 1)
            boss = case.fight.actors[-7]
            self.assertGreater(
                min(
                    distance(cell)
                    for cell in footprint(boss.position, boss.physical_radius)
                ),
                2,
            )
            hero_hp = case.fight.actors[7].hp
            boss_hp, wp = boss.hp, boss.effect_stats[4]
            for _ in range(12):
                if fragment["uid"] not in case.fight.native_effect_areas:
                    break
                case.advance()
            self.assertNotIn(fragment["uid"], case.fight.native_effect_areas)
            self.assertLess(case.fight.actors[7].hp, hero_hp)
            after = case.fight.actors[7].hp
            for _ in range(len(case.fight.order)):
                case.advance()
            self.assertEqual(case.fight.actors[7].hp, after)
            self.assertEqual(case.fight.actors[-7].hp, boss_hp)
            self.assertEqual(case.fight.actors[-7].effect_stats[4], wp)
