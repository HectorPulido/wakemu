import unittest
from unittest.mock import MagicMock, patch

from wakfu_server import misty_isle_supplies as supplies
from wakfu_server.dungeon_entry_payment import InsufficientEntranceItems


class MistyIsleSuppliesTests(unittest.TestCase):
    def setUp(self):
        self.character = dict(id=7, map_id=1423, instance_id=0, x=0, y=0, z=0)
        self.store = MagicMock()
        self.store.character.return_value = self.character
        self.db = self.store.connection.return_value.__enter__.return_value
        self.journal = dict(running=[5332], objectives=[11244, 11245])
        self.load = self.start_patch(
            "wakfu_server.misty_isle_supplies.storage.load_locked",
            return_value=self.journal,
        )
        self.record = self.start_patch(
            "wakfu_server.misty_isle_supplies.storage.record_event"
        )
        self.advance = self.start_patch(
            "wakfu_server.misty_isle_supplies.mission_toolkit.settle",
            return_value=["quest"],
        )
        self.pay = self.start_patch("wakfu_server.native_generic_rewards._payment")
        self.start_patch("wakfu_server.simple_item_actions._idle")

    def start_patch(self, name, **kwargs):
        patcher = patch(name, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def run_command(self, text, **character):
        return supplies.receive(
            self.store,
            9,
            3,
            dict(self.character, **character),
            text,
            loaded=True,
            blocked=False,
        )

    def test_read_instructions_and_repeat_delivery_are_non_mutating(self):
        self.journal["objectives"].remove(11245)
        self.assertIn("/read", self.run_command("!supplies")[1][0])
        self.journal["objectives"] += [11245, 11246]
        self.assertIn("already", self.run_command("!supplies deliver 1")[1][0])
        self.pay.assert_not_called()
        self.advance.assert_not_called()
        self.record.assert_not_called()

    def test_one_delivery_debits_both_exact_materials_before_settling(self):
        after = dict(self.journal, objectives=[11244, 11245, 11247])
        self.load.side_effect = [self.journal, after]
        self.pay.side_effect = [
            (self.character, ["leather"], [{"consumed": 5}]),
            (self.character, ["fiber"], [{"consumed": 10}]),
        ]
        packets, _ = self.run_command("!supplies deliver 2")
        self.assertEqual(packets, ["leather", "fiber", "quest"])
        self.assertEqual(
            [call.args[-1] for call in self.pay.call_args_list],
            [
                {"group_cod": 21048, "group_coe": 5},
                {"group_cod": 20659, "group_coe": 10},
            ],
        )
        self.advance.assert_called_once_with(
            self.db,
            self.store,
            self.character,
            "misty-isle-supplies:11247",
            "generic_action_completed",
            11247,
        )
        self.assertEqual(
            self.record.call_args.args[-1]["items"],
            [{"reference": 21048, "quantity": 5}, {"reference": 20659, "quantity": 10}],
        )

    def test_second_item_shortage_unwinds_transaction_without_progress(self):
        self.pay.side_effect = [
            (self.character, ["plank"], [{"consumed": 5}]),
            InsufficientEntranceItems("missing"),
        ]
        with self.assertRaises(InsufficientEntranceItems):
            self.run_command("!supplies deliver 1")
        self.advance.assert_not_called()
        self.record.assert_not_called()
        self.assertIs(
            self.store.connection.return_value.__exit__.call_args.args[0],
            InsufficientEntranceItems,
        )

    def test_wrong_map_instance_or_distance_is_rejected_before_payment(self):
        for scope in (dict(map_id=1401), dict(instance_id=2), dict(x=3), dict(z=1)):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                self.run_command("!supplies deliver 3", **scope)
        self.pay.assert_not_called()
        self.store.connection.assert_not_called()

    def test_unpublished_delivery_unwinds_instead_of_charging(self):
        self.pay.return_value = self.character, ["food"], [{"consumed": 20}]
        with self.assertRaisesRegex(ValueError, "cannot register"):
            self.run_command("!supplies deliver 3")
        self.record.assert_not_called()
        self.assertIs(
            self.store.connection.return_value.__exit__.call_args.args[0], ValueError
        )

    def test_finale_requires_all_three_delivery_objectives_and_keeps_order(self):
        self.journal["objectives"] += [11246, 11247]
        with self.assertRaisesRegex(ValueError, "current headquarters assignment"):
            self.run_command("!supplies report")
        self.journal["objectives"].append(11248)
        self.assertIn("!supplies report", self.run_command("!supplies")[1][0])
        for action in ("review", "close"):
            with self.assertRaisesRegex(ValueError, "current headquarters assignment"):
                self.run_command(f"!supplies {action}")
        self.advance.assert_not_called()
        self.pay.assert_not_called()

    def test_report_review_and_final_handoff_settle_once_without_material_debits(self):
        self.journal["objectives"] += [11246, 11247, 11248]

        def advance(db, store, character, token, event_kind, objective):
            self.journal["objectives"].append(objective)
            if objective == 11251:
                self.journal.update(running=[], completed=[5332])
            return [objective]

        self.advance.side_effect = advance
        for action, objective in (
            ("report", 11249),
            ("review", 11250),
            ("close", 11251),
        ):
            self.assertEqual(self.run_command(f"!supplies {action}")[0], [objective])
            self.assertEqual(self.record.call_args.args[-1]["action"], action)
            self.assertEqual(self.run_command(f"!supplies {action}")[0], [])
        self.assertEqual(self.journal["completed"], [5332])
        self.assertEqual(self.advance.call_count, 3)
        self.assertEqual(self.record.call_count, 3)
        self.pay.assert_not_called()

    def test_final_handoff_requires_actual_quest_completion(self):
        self.journal["objectives"] += [11246, 11247, 11248, 11249, 11250]
        after = dict(
            self.journal, objectives=[*self.journal["objectives"], 11251], completed=[]
        )
        self.load.side_effect = [self.journal, after]
        with self.assertRaisesRegex(ValueError, "cannot register"):
            self.run_command("!supplies close")
        self.record.assert_not_called()
