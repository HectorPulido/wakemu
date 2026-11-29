"""Reviewed NPC supplies keep one-time starter grants separate from replacements."""

import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from wakfu_server.achievements import (
    conversation_supplies,
    mission_character_events,
    rewards,
    service,
    storage,
)


class ConversationSupplyTests(unittest.TestCase):
    def setUp(self):
        self.row = {
            "id": "seed-starter",
            "reference_id": 5547,
            "action_id": 1269,
            "map_id": 1384,
            "node_id": 5852,
            "choice_id": 13442,
            "quest_id": 5179,
            "item_reference": 31066,
            "quantity": 24,
            "required_completed": [5178],
            "blocked_objectives": [10749],
            "native_source_sha256": "b" * 64,
            "once_per_character": True,
        }
        self.current = {
            "id": 385,
            "account_id": 311,
            "map_id": 1384,
            "instance_id": 0,
            "level": 126,
            "inventory_items": [
                {"character_id": 385, "reference": 31066, "quantity": 1}
            ],
        }
        self.state = {"running": [5179], "completed": [5178], "objectives": []}
        self.actor = {
            "actor_id": -2251799957305547,
            "reference_id": 5547,
            "map_id": 1384,
            "action_ids": [1269],
        }
        self.store = Mock()
        self.store.character.return_value = self.current
        self.db = Mock()
        self.db.transaction.side_effect = nullcontext

    def settle(self, choice=13442):
        return conversation_supplies.settle(
            self.db,
            self.store,
            self.current,
            {"reviewed_item_grants": [self.row]},
            self.actor,
            node_id=5852,
            choice_id=choice,
        )

    def test_exact_starter_can_top_up_existing_seeds_and_cannot_replay(self):
        with (
            patch.object(storage, "load_locked", return_value=self.state),
            patch.object(storage, "record_event", side_effect=[True, False]) as receipt,
            patch.object(storage, "enqueue_reward") as enqueue,
            patch.object(service, "drain_rewards", return_value=[("item", b"")]),
        ):
            self.assertEqual(self.settle(13443), [])
            receipt.assert_not_called()
            self.assertEqual(self.settle(), [("item", b"")])
            self.current["inventory_items"].clear()
            self.assertEqual(self.settle(), [])
        enqueue.assert_called_once_with(
            self.db,
            385,
            5179,
            "reviewed-supply",
            "seed-starter",
            {"aeV": 5, "ckl": [31066, 24]},
        )
        self.assertEqual(receipt.call_count, 2)
        self.assertEqual(receipt.call_args_list[0], receipt.call_args_list[1])
        self.assertEqual(receipt.call_args.args[2], "npc-supply:seed-starter:once")

    def test_supplies_require_earned_active_phase_and_exact_public_scene(self):
        for character, state in (
            (self.current, dict(self.state, completed=[])),
            (self.current, dict(self.state, running=[])),
            (self.current, dict(self.state, objectives=[10749])),
            (dict(self.current, instance_id=123), self.state),
            (dict(self.current, map_id=1390), self.state),
        ):
            with self.subTest(character=character, state=state):
                self.assertFalse(
                    conversation_supplies.eligible(self.row, character, state)
                )

    def test_full_bag_defers_the_starter_until_normal_reward_retry(self):
        pending = {
            "achievement_id": 5179,
            "cycle_key": "reviewed-supply",
            "reward_key": "seed-starter",
            "payload": {"aeV": 5, "ckl": [31066, 24]},
        }
        with (
            patch.object(storage, "load_locked", return_value=self.state),
            patch.object(storage, "record_event", return_value=True),
            patch.object(storage, "enqueue_reward") as enqueue,
            patch.object(storage, "pending_rewards", return_value=[pending]),
            patch.object(storage, "mark_reward_delivered") as delivered,
            patch.object(service, "_owner"),
            patch.object(mission_character_events, "level_changed", return_value=[]),
            patch.object(
                rewards,
                "grant",
                side_effect=[rewards.RewardCapacity("Inventory full"), [("item", b"")]],
            ),
        ):
            self.assertEqual(self.settle(), [])
            enqueue.assert_called_once()
            delivered.assert_not_called()
            self.assertEqual(
                service.drain_rewards(self.db, self.store, self.current),
                [("item", b"")],
            )
            delivered.assert_called_once_with(
                self.db, 385, 5179, "reviewed-supply", "seed-starter"
            )

    def test_older_supplies_still_recover_only_after_stock_is_gone(self):
        self.row.pop("once_per_character")
        with (
            patch.object(storage, "load_locked", return_value=self.state),
            patch.object(storage, "record_event", return_value=True) as receipt,
            patch.object(storage, "pending_rewards", return_value=[]),
            patch.object(rewards, "_item", return_value=[("item", b"")]),
        ):
            self.assertEqual(self.settle(), [])
            receipt.assert_not_called()
            self.current["inventory_items"].clear()
            self.assertEqual(self.settle(), [("item", b"")])
            self.assertEqual(self.settle(), [("item", b"")])
        self.assertNotEqual(
            receipt.call_args_list[0].args[2], receipt.call_args_list[1].args[2]
        )

    def test_full_bag_defers_a_replacement_once_and_a_later_loss_can_recover(self):
        self.row.pop("once_per_character")
        self.current["inventory_items"].clear()
        pending = []

        def reserve(db, owner, quest, cycle, key, payload):
            self.assertEqual(
                (db, owner, quest, key), (self.db, 385, 5179, "seed-starter")
            )
            pending.append(
                dict(
                    achievement_id=quest,
                    cycle_key=cycle,
                    reward_key=key,
                    payload=payload,
                )
            )

        with (
            patch.object(storage, "load_locked", return_value=self.state),
            patch.object(storage, "record_event", return_value=True) as receipt,
            patch.object(storage, "pending_rewards", return_value=pending),
            patch.object(storage, "enqueue_reward", side_effect=reserve) as enqueue,
            patch.object(
                rewards,
                "_item",
                side_effect=[rewards.RewardCapacity("Inventory full"), [("item", b"")]],
            ) as direct,
            patch.object(
                service, "drain_rewards", side_effect=[[], [("item", b"")]]
            ) as drain,
        ):
            self.assertEqual(self.settle(), [])
            self.assertEqual(len(pending), 1)
            cycle = pending[0]["cycle_key"]
            self.assertTrue(cycle.startswith(conversation_supplies.REPLACEMENT_CYCLE))
            self.assertTrue(receipt.call_args.args[2].endswith(cycle.split(":")[1]))
            self.assertEqual(self.settle(), [])
            self.row["id"] = "alternate-native-choice"
            self.assertEqual(self.settle(), [("item", b"")])
            enqueue.assert_called_once()
            self.assertEqual(direct.call_count, 1)
            self.assertEqual(drain.call_count, 2)
            receipt.assert_called_once()
            pending.clear()
            self.assertEqual(self.settle(), [("item", b"")])
            self.assertEqual(direct.call_count, 2)
            self.assertEqual(receipt.call_count, 2)

    def test_non_capacity_item_error_still_propagates(self):
        self.row.pop("once_per_character")
        self.current["inventory_items"].clear()
        with (
            patch.object(storage, "load_locked", return_value=self.state),
            patch.object(storage, "pending_rewards", return_value=[]),
            patch.object(storage, "enqueue_reward") as enqueue,
            patch.object(storage, "record_event") as receipt,
            patch.object(
                rewards, "_item", side_effect=ValueError("Missing stack rule")
            ),
        ):
            with self.assertRaisesRegex(ValueError, "Missing stack rule"):
                self.settle()
        enqueue.assert_not_called()
        receipt.assert_not_called()
