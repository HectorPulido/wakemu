"""The Rii starter is an idempotent supply, not quest completion."""

import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import rii_starter_seed


class RiiStarterSeedTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.db.execute.return_value.fetchone.return_value = None
        self.db.execute.return_value.fetchall.return_value = []
        self.character = {"id": 17, "account_id": 19}
        self.store = Mock()

    def test_overripe_cut_recovers_seed_only_from_owned_flower_with_deficit(self):
        character = dict(self.character, map_id=1385, instance_id=0)
        resource = dict(
            resource_uid=44,
            map_id=1385,
            instance_id=0,
            resource_reference=825,
            stage=4,
        )
        cut = dict(action_id=2271, item_reference=31006, raw_getters={"cvF": 0})
        state = {"running": [5155], "objectives": [], "variables": {"759": 2}}
        with patch.object(rii_starter_seed.storage, "load_locked", return_value=state):
            self.db.execute.return_value.fetchone.return_value = (1,)
            self.assertTrue(
                rii_starter_seed.can_recover_from_cut(self.db, character, resource, cut)
            )
            self.assertEqual(self.db.execute.call_args.args[-1], (44, 17))
            self.db.execute.return_value.fetchone.return_value = None
            self.assertFalse(
                rii_starter_seed.can_recover_from_cut(self.db, character, resource, cut)
            )
            self.db.execute.reset_mock()
            for other in (dict(resource, stage=3), dict(resource, map_id=527)):
                self.assertFalse(
                    rii_starter_seed.can_recover_from_cut(
                        self.db, character, other, cut
                    )
                )
            state["objectives"] = [10598]
            self.assertFalse(
                rii_starter_seed.can_recover_from_cut(self.db, character, resource, cut)
            )
            state["objectives"] = []
            state["variables"]["759"] = 3
            self.assertFalse(
                rii_starter_seed.can_recover_from_cut(self.db, character, resource, cut)
            )
            self.db.execute.assert_not_called()

    def test_missing_seed_records_receipt_before_grant(self):
        with patch.object(
            rii_starter_seed.storage, "record_event", return_value=True
        ) as record, patch.object(
            rii_starter_seed.rewards, "_item", return_value=[(7, b"seed")]
        ) as grant:
            result = rii_starter_seed.grant_if_missing(
                self.db, self.store, self.character
            )
        self.assertEqual(result, [(7, b"seed")])
        self.assertEqual(record.call_count, 1)
        self.assertEqual(record.call_args.args[3]["quantity"], 3)
        grant.assert_called_once_with(self.db, self.store, self.character, 31007, 3)

    def test_existing_receipt_is_authoritative_after_inventory_changes(self):
        self.db.execute.side_effect = [
            Mock(
                fetchone=Mock(
                    return_value={
                        "payload": {
                            "kind": "reconstructed_rii_starter_seed",
                            "quest_id": 5155,
                            "reference": 31007,
                            "quantity": 3,
                        }
                    }
                )
            )
        ]
        with patch.object(
            rii_starter_seed.storage, "record_event"
        ) as record, patch.object(rii_starter_seed.rewards, "_item") as grant:
            self.assertEqual(
                rii_starter_seed.grant_if_missing(self.db, self.store, self.character),
                [],
            )
        record.assert_not_called()
        grant.assert_not_called()

    def test_owned_seed_does_not_create_receipt_or_grant(self):
        self.db.execute.side_effect = [
            Mock(fetchone=Mock(return_value=None)),
            Mock(fetchall=Mock(return_value=[{"quantity": 2}, {"quantity": 1}])),
        ]
        with patch.object(
            rii_starter_seed.storage, "record_event"
        ) as record, patch.object(rii_starter_seed.rewards, "_item") as grant:
            self.assertEqual(
                rii_starter_seed.grant_if_missing(self.db, self.store, self.character),
                [],
            )
        record.assert_not_called()
        grant.assert_not_called()

    def test_owned_partial_supply_only_receives_the_difference(self):
        self.db.execute.side_effect = [
            Mock(fetchone=Mock(return_value=None)),
            Mock(fetchall=Mock(return_value=[{"quantity": 1}])),
        ]
        with patch.object(
            rii_starter_seed.storage, "record_event", return_value=True
        ) as record, patch.object(
            rii_starter_seed.rewards, "_item", return_value=[]
        ) as grant:
            rii_starter_seed.grant_if_missing(self.db, self.store, self.character)
        grant.assert_called_once_with(self.db, self.store, self.character, 31007, 2)
        self.assertEqual(record.call_args.args[3]["quantity"], 2)

    def test_rejects_changed_native_seed(self):
        with patch("wakfu_server.planting.SEEDS", {31007: {"resource_reference": 999}}):
            with self.assertRaises(ValueError):
                rii_starter_seed.grant_if_missing(self.db, self.store, self.character)
        self.db.execute.assert_not_called()

    def test_rejects_malformed_existing_receipt(self):
        self.db.execute.return_value.fetchone.return_value = {
            "payload": {"kind": "reconstructed_rii_starter_seed", "quantity": 0}
        }
        with self.assertRaises(ValueError):
            rii_starter_seed.grant_if_missing(self.db, self.store, self.character)
        self.assertEqual(self.db.execute.call_count, 1)

    def test_refresh_targets_only_delivered_character_and_only_inventory_changes(self):
        with patch(
            "wakfu_server.inventory_move.reload_inventory", return_value={"id": 17}
        ) as reload:
            unchanged = rii_starter_seed.refresh_after_delivery(
                self.store, 19, self.character, [(13832, b"")]
            )
            changed = rii_starter_seed.refresh_after_delivery(
                self.store, 19, self.character, [(12471, b"")]
            )
        self.assertIs(unchanged, self.character)
        self.assertEqual(changed, {"id": 17})
        reload.assert_called_once_with(self.store, 19, self.character)


if __name__ == "__main__":
    unittest.main()
