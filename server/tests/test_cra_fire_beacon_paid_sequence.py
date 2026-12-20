"""Protect the single fire reaction and the caster's next playable turn."""
import os
import unittest


@unittest.skipUnless(
    os.environ.get("WAKFU_TEST_GRANTEDCAST") == "1", "native runtime opt-in"
)
class CraFireBeaconTests(unittest.TestCase):
    def test_fulminante_hits_neighbor_once_then_turns_resume_after_desbalizaje(self):
        from test_guide_rogue_fogger_cra_runtime import PaidSequence

        seq = PaidSequence(self, 9, active=(4820,))
        seq.reach(7)
        x, y, z = seq.fight.actors[-7].position
        cell = (x - 1, y, z)
        seq.cast(7, 4807, cell)
        self.assertEqual(len(seq.summons(7, {3800})), 1)

        start = len(seq.fight.events)
        before = seq.fight.actors[-7].hp
        seq.cast(7, 4820, cell)
        hits = [
            event
            for event in seq.fight.events[start:]
            if event["kind"] == "damage" and event.get("target_id") == -7
        ]
        self.assertEqual(len(hits), 1)
        self.assertLess(seq.fight.actors[-7].hp, before)
        seq.cast(7, 6349, cell)
        self.assertFalse(seq.summons(7, {3800}))
        seq.reach(7, next_cycle=True)
        seq.cast(7, 4807, cell)
        self.assertEqual([a.position for a in seq.summons(7, {3800})], [cell])
