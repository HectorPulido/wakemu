"""The settlement preview owns its PA maps even when retirement aborts."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import test_combat_summon_retirement as fixture
from wakfu_server import combat_summon_lifecycle as lifecycle
from wakfu_server import combat_summon_retirement as retirement


class SummonRetirementPACopyTests(unittest.TestCase):
    def test_shared_maps_custom_copy_rollback_and_retry(self):
        fight, owner, _, summon = fixture.SummonRetirementTests().fight()
        slot = summon.native_obstacle_id
        fight._resolution_depth = 1
        fight.apply_effect_damage(owner.id, summon.id, summon.hp)
        fight._resolution_depth = 0
        sequence = fight.sequence
        minima = summon.effect_minima
        summon.effect_base_minima = fight.minima_alias = minima
        copies = []

        class CustomMaxima(dict):
            def __deepcopy__(self, memo):
                copies.append(self)
                return type(self)(self)

        maxima = summon.effect_maxima = CustomMaxima(summon.effect_maxima)
        retire = retirement._retire_one

        def checked_copy(source, memo):
            self.assertIs(source, fight)
            self.assertIsNot(memo[id(minima)], minima)
            self.assertNotIn(id(maxima), memo)
            return deepcopy(source, memo)

        def reject_after_retirement(preview, actor_id):
            self.assertTrue(retire(preview, actor_id))
            actor = preview.actors[actor_id]
            self.assertEqual(actor.native_obstacle_id, -1)
            self.assertIs(actor.effect_minima, preview.minima_alias)
            self.assertIs(actor.effect_base_minima, preview.minima_alias)
            actor.effect_minima[14] = -1
            actor.effect_maxima[14] = 1
            raise ValueError("Rejected after retirement")

        with patch.object(lifecycle, "deepcopy", side_effect=checked_copy):
            with patch.object(retirement, "_retire_one", reject_after_retirement):
                with self.assertRaisesRegex(ValueError, "Rejected after retirement"):
                    lifecycle.prepare_retirements(fight)
            self.assertEqual((minima[14], maxima[14]), (0, 100))
            self.assertEqual(fight.sequence, sequence)
            self.assertEqual(summon.native_obstacle_id, slot)
            self.assertIsNotNone(fight.native_qi_slots[slot])
            plan = lifecycle.prepare_retirements(fight)
        self.assertEqual(len(copies), 2)
        self.assertEqual(plan.publish(), (summon.id,))
        self.assertIs(fight.actors[summon.id], summon)
        self.assertEqual(summon.native_controller_id, owner.id)
        self.assertIs(summon.effect_minima, minima)
        self.assertIs(summon.effect_maxima, maxima)
        self.assertIsNone(fight.native_qi_slots[slot])
