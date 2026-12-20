"""The Rii starter is an idempotent supply, not quest completion."""

from contextlib import nullcontext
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

    def test_stranded_replacement_has_no_counter_credit_or_repeat_on_reopen(self):
        character = dict(self.character, map_id=1385, instance_id=0)
        state = {"running": [5155], "objectives": [10599, 10600]}
        self.db.transaction.side_effect = nullcontext
        self.db.execute.return_value.fetchone.side_effect = [
            None,
            {"attempts": 3, "growing": 0},
            None,
            {"attempts": 3, "growing": 0},
            None,
            {"attempts": 4, "growing": 0},
        ]
        with patch.object(
            rii_starter_seed.storage, "load_locked", return_value=state
        ), patch.object(
            rii_starter_seed.storage, "record_event", side_effect=[True, False, True]
        ) as reserve, patch.object(
            rii_starter_seed.rewards, "_item", return_value=[(12471, b"seed")]
        ) as grant:
            outcomes = [
                rii_starter_seed.recover_if_stranded(self.db, self.store, character)
                for _ in range(3)
            ]
        self.assertEqual(
            [[code for code, _ in row] for row in outcomes],
            [[12471, 349], [], [12471, 349]],
        )
        self.assertEqual(
            [c.args[2] for c in reserve.call_args_list],
            [
                "rii-flower-rescue:5155:3",
                "rii-flower-rescue:5155:3",
                "rii-flower-rescue:5155:4",
            ],
        )
        self.assertEqual(grant.call_count, 2)
        grant.assert_called_with(self.db, self.store, character, 31007, 1)
        self.assertEqual(state, {"running": [5155], "objectives": [10599, 10600]})

    def test_replacement_requires_running_lesson_and_no_usable_supply(self):
        character = dict(self.character, map_id=1385, instance_id=0)
        state = {"running": [5155], "objectives": []}
        self.db.execute.return_value.fetchone.side_effect = [
            (1,),
            None,
            {"attempts": 3, "growing": 1},
        ]
        with patch.object(
            rii_starter_seed.storage, "load_locked", return_value=state
        ) as load:

            def check(actor):
                self.assertEqual(
                    rii_starter_seed.recover_if_stranded(self.db, self.store, actor), []
                )

            check(dict(character, map_id=527))
            check(dict(character, instance_id=1))
            load.assert_not_called()
            check(character)
            check(character)
            state["objectives"] = [10598, 10599, 10600]
            check(character)
            state.update(running=[], objectives=[])
            check(character)
        self.db.transaction.assert_not_called()

    def test_every_destructive_cut_recovers_seed_only_from_owned_flower_with_deficit(
        self,
    ):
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
            for stage, action in ((2, 2268), (3, 2270), (4, 2271)):
                with self.subTest(stage=stage):
                    self.assertTrue(
                        rii_starter_seed.can_recover_from_cut(
                            self.db,
                            character,
                            dict(resource, stage=stage),
                            dict(cut, action_id=action),
                        )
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
