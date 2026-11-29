"""The existing sanctuary chest grants the account artifact once."""

import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from wakfu_server import owned_story_mechanics
from wakfu_server.items import account_quest_inventory


class SanctuaryBootsTests(unittest.TestCase):
    def setUp(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_story_profiles/ohwymi-sanctuary-807.native.v1.json"
        )
        self.native = json.loads(source.read_text())
        self.action = self.native["programs"]["21956"]["groups"][0]["actions"][0]
        self.effect = dict(source_id=21956, effect_reference=560, table_id=2391)
        self.loot = next(
            row for row in self.action["effects"] if row["action_reference"] == 560
        )
        self.character = dict(
            account_id=7,
            exploration_secrets={"account_item_refs": (18103,)},
        )
        self.db = Mock()

    def authorizes(self, *, effect=None, loot=None):
        return owned_story_mechanics._loot_source_allowed(
            self.db,
            None,
            self.character,
            {"map_id": 807},
            self.effect if effect is None else effect,
            self.action,
            self.loot if loot is None else loot,
        )

    def test_projected_item_does_not_block_physical_pickup_and_owned_item_does(self):
        with (
            patch.object(
                owned_story_mechanics, "allowed", return_value=True
            ) as allowed,
            patch.object(
                account_quest_inventory, "payment", return_value=None
            ) as owned,
        ):
            self.assertTrue(self.authorizes())
            owned.assert_called_once_with(self.db, 7, 18103, 1, lock=True)
            self.assertEqual(
                allowed.call_args.args[-1],
                "GetRealLevel() >= 115 and IsAchievementComplete(1772)",
            )
            owned.return_value = {"account_id": 7, "reference": 18103, "quantity": 1}
            self.assertFalse(self.authorizes())

    def test_unearned_arrival_changed_guard_and_foreign_source_fail_closed(self):
        with (
            patch.object(owned_story_mechanics, "allowed", side_effect=[True, False]),
            patch.object(account_quest_inventory, "payment") as owned,
        ):
            self.assertFalse(self.authorizes())
            owned.assert_not_called()
        with (
            patch.object(
                owned_story_mechanics, "allowed", return_value=True
            ) as allowed,
            patch.object(account_quest_inventory, "payment") as owned,
        ):
            changed = {**self.loot, "criterion": ""}
            with self.assertRaisesRegex(ValueError, "exact native guard"):
                self.authorizes(loot=changed)
            owned.assert_not_called()
            self.authorizes(effect={**self.effect, "source_id": 21955})
            self.assertEqual(allowed.call_args.args[-1], self.loot["criterion"])
            owned.assert_not_called()
