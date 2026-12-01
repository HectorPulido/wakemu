"""Exact owner-only Neo HQ bindings for the installed progress table and Jonk."""

import struct
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server import neo_raid_dialogue, npc_world
from wakfu_server.achievements import neo_raid_claims, neo_raid_scope


class NeoRaidHeadquartersTests(TestCase):
    def test_progress_table_uses_only_the_installed_scene_and_activation(self):
        owner = dict(map_id=1464, instance_id=0)
        self.assertEqual(neo_raid_dialogue._native_table()["id"], 35367)
        self.assertTrue(
            neo_raid_dialogue.recognizes_table(owner, struct.pack(">qHH", 35367, 0, 0))
        )
        self.assertFalse(
            neo_raid_dialogue.recognizes_table(owner, struct.pack(">qHH", 35367, 1, 0))
        )
        self.assertFalse(
            neo_raid_dialogue.recognizes_table(
                dict(owner, instance_id=1), neo_raid_dialogue.TABLE_ACTION
            )
        )

    def test_only_enrolled_intro_owner_receives_the_exact_native_actor(self):
        owner = dict(id=12, account_id=34, map_id=1464, instance_id=0)
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = {
            "snapshot": {"completed": [5609]}
        }
        with patch.object(
            neo_raid_scope,
            "for_owner",
            side_effect=lambda _db, c: True if c["id"] == 12 else None,
        ):
            row = neo_raid_dialogue.for_owner(db, owner)
            self.assertEqual(row, neo_raid_claims.PLACEMENT)
            self.assertEqual((row["x"], row["y"], row["z"]), (1, 2, 0))
            self.assertEqual(npc_world.spawn(row)[0], 12608)
            self.assertIsNone(neo_raid_dialogue.for_owner(db, dict(owner, id=13)))
            db.execute.return_value.fetchone.return_value = {
                "snapshot": {"completed": []}
            }
            self.assertIsNone(neo_raid_dialogue.for_owner(db, owner))

    def test_intro_refresh_only_on_real_own_hq_completion(self):
        current = dict(id=12, map_id=1464, instance_id=0)
        packet = (13422, struct.pack(">qiq", 12, 5609, 10))
        self.assertTrue(neo_raid_dialogue.introduction_completed(current, [packet]))
        self.assertFalse(
            neo_raid_dialogue.introduction_completed(
                dict(current, map_id=527), [packet]
            )
        )
        self.assertFalse(
            neo_raid_dialogue.introduction_completed(dict(current, id=13), [packet])
        )
