"""Ordered Iop casts against a living adjacent target on native terrain."""
import os
import unittest


@unittest.skipUnless(
    os.environ.get("WAKFU_TEST_GRANTEDCAST") == "1", "native runtime opt-in"
)
class IopPaidComboTests(unittest.TestCase):
    def sequence(self, active, spells, state):
        from test_combat_iop_cast_boundary_runtime import IopCastBoundaryRuntimeTests

        helper = IopCastBoundaryRuntimeTests()
        character, monster, fight, deck, rng = helper.fixture(active, distance=1)
        self.assertFalse(
            any(s.reference == state for s in fight.actors[7].state_ledger.entries)
        )
        levels = []
        positions = [fight.actors[-7].position]
        for action, spell in enumerate(spells, 2):
            caster = fight.actors[7]
            tx, _ = helper.cast((character, monster, fight, deck, rng), spell, action)
            fight = tx.fight
            after = fight.actors[7]
            self.assertEqual(caster.ap - after.ap, tx.plan["costs"]["ap"])
            self.assertEqual(caster.mp - after.mp, tx.plan["costs"]["mp"])
            self.assertEqual(
                caster.effect_stats[4] - after.effect_stats[4], tx.plan["costs"]["wp"]
            )
            self.assertGreater(fight.actors[-7].hp, 0)
            positions.append(fight.actors[-7].position)
            levels.append(
                sum(s.level for s in after.state_ledger.entries if s.reference == state)
            )
        return (character, monster, fight, deck, rng), levels, positions

    def test_rafaga_twice_then_bofetada_pushes_two_cells_and_turns_continue(self):
        from test_aniripsa_grant_summon_pipeline import AniripsaGrantSummonPipelineTests

        fixture, levels, positions = self.sequence(
            [4786, 4787], (4786, 4786, 4787), 3445
        )
        self.assertEqual(levels, [1, 2, 0])
        x, y, z = positions[0]
        self.assertEqual(positions, [positions[0]] * 3 + [(x + 2, y, z)])
        fight = fixture[2]
        turns = AniripsaGrantSummonPipelineTests()
        for next_actor in (-7, 7):
            turns.end_current_turn(fight, fixture)
            self.assertEqual(fight.current.id, next_actor)

    def test_borrasca_twice_then_uppercut_grants_twenty_preparation_until_jabs(self):
        _, levels, _ = self.sequence([4785], (8402, 8402, 8403, 4785), 3462)
        self.assertEqual(levels, [0, 0, 20, 0])
