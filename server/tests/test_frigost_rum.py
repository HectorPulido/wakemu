import unittest
from unittest.mock import patch

from wakfu_server import frigost_rum


class FrigostRumTests(unittest.TestCase):
    def test_only_the_installed_journal_display_opens_its_mission(self):
        journal = {
            "map_id": 507,
            "object_id": 18081,
            "descriptor_id": 111,
            "group_id": 121,
            "native_action_id": 120,
            "wire_action": 0,
            "effects": [
                {
                    "effect_reference": 267,
                    "effect_type": 1,
                    "criterion": "",
                    "parameters": ["false"],
                }
            ],
        }
        self.assertTrue(frigost_rum.is_journal(journal))
        self.assertFalse(frigost_rum.is_journal(dict(journal, wire_action=1)))
        self.assertFalse(frigost_rum.is_journal(dict(journal, effects=[])))

    def test_only_ordinary_public_chafer_contracts_qualify(self):
        row = {
            "quest_id": 1186,
            "map_id": 507,
            "item_reference": 15853,
            "monster_reference": 2344,
            "consumer": frigost_rum.DISTILLERY_CONSUMER,
            "public_group": {"required_objectives": [], "loot_objective_id": 2144},
        }
        self.assertTrue(frigost_rum.qualifies_loot_contract(row))
        self.assertFalse(frigost_rum.qualifies_loot_contract(dict(row, map_id=525)))
        self.assertFalse(
            frigost_rum.qualifies_loot_contract(dict(row, monster_reference=2390))
        )
        self.assertFalse(
            frigost_rum.qualifies_loot_contract(
                dict(row, consumer=dict(row["consumer"], quantity=4))
            )
        )

    @patch("wakfu_server.achievements.mission_toolkit.settle")
    def test_successful_native_bottle_use_emits_only_its_item_event(self, settle):
        db, store, character = object(), object(), {"id": 12}
        self.assertEqual(frigost_rum.settle_drink(db, store, character, 15853, {}), [])
        with self.assertRaisesRegex(ValueError, "native state"):
            frigost_rum.settle_drink(db, store, character, 15856, {"states": []})
        settle.assert_not_called()
        settle.return_value = [(1, b"reward")]
        packet = frigost_rum.settle_drink(
            db, store, character, 15856, {"states": [{"state_id": 1821, "level": 1}]}
        )
        self.assertEqual(packet, settle.return_value)
        self.assertEqual(settle.call_args.args[:3], (db, store, character))
        self.assertTrue(settle.call_args.args[3].startswith("frigost-rum-drink:"))
        self.assertEqual(settle.call_args.args[4:], ("item_action_completed", 15856))
