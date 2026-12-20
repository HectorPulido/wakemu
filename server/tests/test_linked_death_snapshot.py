"""Death preflight must not clone a linked actor's owning combat graph."""

import struct
import unittest
from unittest.mock import patch

from wakfu_server.combat_characteristic_link import bind_characteristic_stats
from wakfu_server.combat_death import death_messages
from wakfu_server.combat_native_death_status import initialize_fresh_bje_death_status
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_state import Actor, Fight
from wakfu_server.combat_state_ledger import RunningState
from wakfu_server.combat_state_membership import membership_actor_live


class LinkedDeathSnapshotTests(unittest.TestCase):
    def test_linked_npc_death_preflights_only_its_status_and_commits_once(self):
        player = Actor(7, 0, (0, 0, 0), 60, 6, 3, 10, 35, 3, True)
        target = Actor(-8, 1, (1, 0, 0), 30, 4, 3, 1, 35)
        fight = Fight(
            3225,
            [player, target],
            [player.position, target.position],
            {0: {player.position}, 1: {target.position}},
        )
        fight.phase = "active"
        runtime = RuntimeMessages(fight)
        for actor in fight.actors.values():
            actor.effect_stats = {7: 20, 103: 10}
        bind_characteristic_stats(fight)
        stats = target.effect_stats
        self.assertIs(stats._fight, fight)
        ledger = target.state_ledger
        ledger._entries = (
            RunningState(
                101, 42, 1, player.id, target.id, -1, "target", False, (), 0, True, None
            ),
        )
        owner = fight.native_retained_records.owner
        self.assertIn(101, membership_actor_live(owner))
        initialize_fresh_bje_death_status(target)
        target.native_world_properties = frozenset()
        target.hp = 0
        original = target.native_death_status
        before = dict(original)

        # A rejected wire preview cannot leak its native status or action ID.
        with patch.object(
            RuntimeMessages, "_flush", side_effect=ValueError("wire failure")
        ):
            with self.assertRaisesRegex(ValueError, "wire failure"):
                death_messages(runtime, target.id)
        self.assertIs(target.native_death_status, original)
        self.assertEqual(original, before)
        self.assertEqual(runtime.action_id, 0)
        self.assertFalse(getattr(runtime, "_reported_deaths", set()))

        packets = death_messages(runtime, target.id)
        self.assertEqual([op for op, _ in packets], [12727, 12727, 13420])
        self.assertEqual(
            [struct.unpack(">iiiqB", body) for op, body in packets if op == 12727],
            [(fight.id, 1, -1, target.id, state) for state in (0, 2)],
        )
        self.assertIsNot(target.native_death_status, original)
        self.assertEqual(original, before)
        self.assertTrue(target.native_death_status["mwD"])
        self.assertEqual(target.native_death_status["last_writer"], "owned.aTS.F.type2")
        self.assertIs(fight.actors[target.id], target)
        self.assertIs(target.effect_stats, stats)
        self.assertIs(stats._fight, fight)
        self.assertIs(target.state_ledger, ledger)
        self.assertIn(101, membership_actor_live(owner))
        with self.assertRaisesRegex(ValueError, "already reported"):
            death_messages(runtime, target.id)
        self.assertEqual(runtime.action_id, 1)
