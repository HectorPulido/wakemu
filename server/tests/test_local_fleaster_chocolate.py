"""Test the scoped Bell King producer without enabling the seasonal World."""

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.achievements import local_etnop_daily
from wakfu_server.achievements import local_fleaster_chocolate as fleaster


def journal():
    return dict(
        running=[],
        completed=[],
        objectives=[],
        tracking=[],
        completion_dates={},
        recent=[],
        variables={},
    )


DEFINITION = {
    "cjJ": [
        dict(d=objective, ckf=[dict(ckn=[int(variable)])])
        for objective, variable in [
            (5176, "514"),
            *((row[0], row[1]) for row in fleaster.CHOCOLATES.values()),
        ]
    ],
    "cjK": [dict(d=4154, aeV=2, ckk=False, ckl=[361], native_class="aJP")],
}


class LocalFleasterChocolateTests(TestCase):
    def test_native_thresholds_wait_for_seven_separate_dailies(self):
        uses = {item: row[2] for item, row in fleaster.CHOCOLATES.items()}
        after, objectives, completed = fleaster._progress(
            journal(), DEFINITION, 6, uses, 1
        )
        self.assertEqual(objectives, list(range(6968, 6973)))
        self.assertEqual(after["running"], [2610])
        self.assertEqual(completed, [])
        after, objectives, completed = fleaster._progress(after, DEFINITION, 7, uses, 2)
        self.assertEqual(objectives, [5176])
        self.assertEqual(completed, [2610])
        self.assertEqual(after["completion_dates"], {"2610": 2})
        self.assertEqual(
            fleaster._progress(after, DEFINITION, 8, uses, 3),
            (after, [], []),
        )

    def test_old_counter_values_are_not_proof_of_chocolate_uses(self):
        before = dict(journal(), variables={"560": 20, "561": 2})
        after, objectives, completed = fleaster._progress(before, DEFINITION, 7, {}, 1)
        self.assertEqual(objectives, [5176])
        self.assertEqual(completed, [])
        self.assertEqual(after["variables"]["560"], 20)

    def test_only_first_two_native_finals_create_local_prize_claims(self):
        db = Mock()
        with patch.object(fleaster.storage, "enqueue_reward") as enqueue:
            fleaster._prizes(db, 1, 2574, (8, 9, 10, 11))
        self.assertEqual(
            [call.args[3:] for call in enqueue.call_args_list],
            [
                (
                    f"local-fleaster-prize:{cycle}",
                    f"chocolate:{ref}",
                    {"aeV": 5, "ckl": [ref, quantity]},
                )
                for cycle in (8, 9)
                for ref, quantity in fleaster.FAIR_PRIZE
            ],
        )
        self.assertEqual(
            {reference: 2 * quantity for reference, quantity in fleaster.FAIR_PRIZE},
            {reference: rule[2] for reference, rule in fleaster.CHOCOLATES.items()},
        )

    def test_mixed_owner_and_reused_fight_cannot_fill_seven_cycles(self):
        db = Mock()
        receipt = dict(
            cycle_index=5,
            admission=local_etnop_daily._acceptance_fact(1),
            victory=dict(kind=local_etnop_daily.POLICY, fight_id=6),
        )
        rows = db.execute.return_value.fetchall
        rows.return_value = [receipt]
        self.assertEqual(fleaster._earned_cycles(db, 1), [5])
        with self.assertRaises(ValueError):
            fleaster._earned_cycles(db, 2)
        rows.return_value = [receipt, dict(receipt, cycle_index=6)]
        with self.assertRaises(ValueError):
            fleaster._earned_cycles(db, 1)

    def test_selected_native_uses_record_one_fact_and_gate_plan(self):
        db, store = Mock(), Mock()
        store.now.return_value = datetime(2026, 4, 10, tzinfo=timezone.utc)
        character = {"id": 1, "account_id": 2, "level": 20}
        item = {"uid": 5, "reference": 11376}
        correct = {"states": [{"state_id": 1209, "level": 25}], "heal": None}
        fruit = {"states": [{"state_id": 1209, "level": 24}], "heal": None}
        with (
            patch.object(local_etnop_daily, "_eligible", return_value=True),
            patch.object(fleaster, "_earned_cycles", return_value=[8]) as cycles,
            patch.object(fleaster, "_earned_uses", return_value={}),
            patch.object(fleaster, "_definition", return_value=DEFINITION),
            patch.object(fleaster.storage, "load_locked", return_value=journal()),
            patch.object(fleaster.storage, "store") as save,
            patch.object(fleaster.storage, "record_event", return_value=True) as events,
        ):
            cycles.return_value = []
            self.assertEqual(fleaster.consume(db, store, character, item, correct), [])
            events.assert_not_called()
            cycles.return_value = [8]
            with self.assertRaises(ValueError):
                fleaster.consume(db, store, character, item, fruit)
            events.assert_not_called()
            self.assertTrue(fleaster.consume(db, store, character, item, correct))
            self.assertEqual(events.call_args.args[3]["item_uid"], 5)
            self.assertEqual(save.call_args.args[2]["variables"]["561"], 1)
        self.assertTrue(
            fleaster._valid_plan(19313, {"states": [], "heal": {"values": [10, 2, 4]}})
        )
        self.assertFalse(
            fleaster._valid_plan(19313, {"states": [], "heal": {"values": [100, 2, 4]}})
        )
