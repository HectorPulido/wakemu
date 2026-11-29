"""Verify that a story marker retains its world ownership when combat starts."""

import unittest
from unittest.mock import Mock, patch

from wakfu_server import consumable_buffs


class StoryMarkerCombatAdmissionTests(unittest.TestCase):
    def test_retained_placement_detaches_only_the_attested_world_marker(self):
        marker = dict(
            uid=1,
            state_id=2939,
            combat_id=1320,
            clock="event",
            effect_ids=[],
            metadata=dict(
                native_marker_generic=400,
                native_marker_effect_id=116189,
                source_sha256="a" * 64,
            ),
            native_origin=dict(
                kind="owned-story-native-marker",
                state_id=2939,
                character_id=369,
                source_sha256="a" * 64,
            ),
        )
        food = dict(uid=2, state_id=2941, combat_id=1321, clock="event")
        store, db = Mock(), Mock()
        before = (marker, food)
        after = (dict(marker, combat_id=None), food)
        with (
            patch.object(consumable_buffs, "_context", return_value=1),
            patch.object(
                consumable_buffs, "active_states", side_effect=(before, after)
            ),
        ):
            self.assertEqual(
                consumable_buffs.enter_combat(store, db, 369, 1321), (food,)
            )
        self.assertEqual(db.execute.call_args.args[1], ([1], 1321, 369))
