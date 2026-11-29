"""Keep the Despair book and private challenges on their original action lanes."""

import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import source_quest_encounters as encounters


class DespairQuestSourcesTests(unittest.TestCase):
    def setUp(self):
        profile = Path(encounters.__file__).parent / "quest_source_profiles"
        self.crypt, self.meeting = json.loads(
            (profile / "kingdom-of-despair-4952.v1.json").read_text()
        )["bindings"]

    def test_book_request_cannot_launch_the_crypt_combat(self):
        with patch.object(
            encounters, "_all_bindings", return_value=(self.crypt, self.meeting)
        ):
            self.assertTrue(
                encounters.recognizes(1350, struct.pack(">qHH", 33237, 0, 0))
            )
            self.assertFalse(
                encounters.recognizes(1350, struct.pack(">qHH", 33237, 1, 0))
            )
            self.assertFalse(
                encounters.recognizes(1351, struct.pack(">qHH", 33237, 0, 0))
            )

    def test_owner_roster_and_exact_fight_are_required(self):
        db = Mock()
        key = (1350, 0, 22)
        members = [{"id": -100}]
        db.execute.return_value.fetchone.return_value = {
            "payload": dict(
                owner=385,
                binding=self.crypt["id"],
                group_key=list(key),
                members=members,
                fight_id=42,
            )
        }
        self.assertTrue(encounters.despair_private_group(db, {"id": 385}, members, key))
        self.assertFalse(
            encounters.despair_private_group(db, {"id": 386}, members, key)
        )
        self.assertFalse(
            encounters.despair_private_group(db, {"id": 385}, [{"id": -101}], key)
        )
        self.assertTrue(encounters.requires_normal_victory(db, 385, 42))
        self.assertFalse(encounters.requires_normal_victory(db, 385, 43))
