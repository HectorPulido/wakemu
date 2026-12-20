"""Jondo must be able to inspect cold source indexes on a shared-turn clone."""

from copy import deepcopy
import unittest

from wakfu_server.monsters import native_abilities
from wakfu_server.wakia_bridge.wakfu_ai.bridge.jondo_snapshot import build_snapshot


class JondoRetainedSnapshotTests(unittest.TestCase):
    def test_cold_native_condition_reads_preserve_source_identity(self):
        from jondo_native_support_probe import _oracle, build_fixture

        for reference in (3783, 3784):
            with self.subTest(reference=reference):
                oracle = _oracle(build_fixture(reference, 15))
                # The shared turn worker plans against a fresh runtime clone.
                oracle.runtime = deepcopy(oracle.runtime)
                fight = oracle.runtime.fight
                fight.turn_index = fight.order.index(-7)
                index = fight._native_retained_owner.source_parents
                pending = set(index.dirty)
                self.assertTrue(pending)
                before = oracle.state_identity(oracle.runtime)

                snapshot = build_snapshot(oracle)

                self.assertEqual(snapshot["source"]["nativeIdentity"], before)
                self.assertEqual(oracle.state_identity(oracle.runtime), before)
                self.assertEqual(index.dirty, pending)
                self.assertEqual(
                    {spell["id"] for spell in snapshot["spells"]},
                    {spell["spell_id"] for spell in native_abilities(reference, 15)},
                )
                # A normal read after projection must still reconcile the index.
                self.assertIsNotNone(index.parents(index.maps))
                self.assertFalse(index.dirty)
