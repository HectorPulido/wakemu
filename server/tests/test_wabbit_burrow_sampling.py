"""Finite owned samples keep their physical receipts and require carried vials."""

from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server import quest_resource_slots


class WabbitBurrowSamplingTests(TestCase):
    def test_same_owner_cannot_collect_a_position_after_reentry(self):
        profile = {
            "id": "wabbit-royal-burrow-samples",
            "map_id": 592,
            "replenishment": quest_resource_slots.FINITE_SAMPLES,
            "owned_story": {"owner_id": 41},
        }
        source = {
            "resource_uid": 17,
            "enabled": True,
            "policy": profile,
            "x": -15,
            "y": 4,
            "z": 0,
            "stage": 2,
        }
        receipts = set()

        def record_event(_db, character_id, key, _evidence):
            identity = (character_id, key)
            if identity in receipts:
                return False
            receipts.add(identity)
            return True

        db = Mock()
        query = db.execute.return_value
        with (
            patch(
                "wakfu_server.achievements.storage.record_event",
                side_effect=record_event,
            ),
            patch("wakfu_server.fixed_resource_slots.restore_resource") as restore,
        ):
            query.fetchone.return_value = source
            result = quest_resource_slots.apply(db, Mock(), source, "first")
            self.assertEqual(result["stage"], 0)
            restore.assert_not_called()
            query.fetchone.return_value = dict(source, enabled=False)
            with self.assertRaisesRegex(ValueError, "disappeared"):
                quest_resource_slots.apply(db, Mock(), source, "replayed")
            new_instance_source = dict(source, resource_uid=99)
            query.fetchone.return_value = new_instance_source
            with self.assertRaisesRegex(ValueError, "already been collected"):
                quest_resource_slots.apply(db, Mock(), new_instance_source, "new-entry")
        self.assertEqual(len(receipts), 1)

    def test_missing_vial_blocks_product_and_success_uses_normal_inventory(self):
        character = {"account_id": 12, "id": 41}
        authorization = {
            "sample_exchange": {"cost_reference": 17537, "product_reference": 17536},
            "occupation_token": "trusted",
        }
        store, db = Mock(), Mock()
        with (
            patch("wakfu_server.native_generic_rewards._payment") as payment,
            patch("wakfu_server.item_action_delivery.grant_outputs") as grant,
            patch(
                "wakfu_server.achievements.mission_toolkit.settle", return_value=[]
            ) as settle,
        ):
            payment.side_effect = ValueError("Missing required carried item")
            with self.assertRaisesRegex(ValueError, "Missing required"):
                quest_resource_slots.products(
                    store, db, 12, 1, character, authorization
                )
            grant.assert_not_called()
            settle.assert_not_called()

            payment.side_effect = None
            payment.return_value = (character, [(13879, b"debit")], [])
            grant.return_value = {
                "character": character,
                "packets": [(13879, b"credit")],
            }
            result = quest_resource_slots.products(
                store, db, 12, 1, character, authorization
            )
            payment.assert_called_with(
                db, store, character, {"group_cod": 17537, "group_coe": 1}
            )
            grant.assert_called_once_with(store, db, 12, 1, character, {17536: 1})
            settle.assert_called_once_with(
                db,
                store,
                character,
                token="trusted",
                kind="owned_sample_collected",
                reference=17536,
            )
            self.assertEqual(result["packets"], [(13879, b"debit"), (13879, b"credit")])
