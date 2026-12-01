from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

from wakfu_server.achievements import percedal_training_settlement as settlement

from . import test_percedal_training as fixture


class PercedalSettlementTests(TestCase):
    def setUp(self):
        source = fixture.PercedalTrainingTests()
        source.setUp()
        self.character = source.character
        self.fight = source.fight
        self.state = source.state
        self.definition = source.definition
        self.fight.percedal_training_admission = source.admission.record()
        del self.fight.percedal_training_admission["matching_quest_ids"]
        self.fight.percedal_opening_summon = source.summon.record()
        self.party = [
            {"character_id": character_id, "account_id": account_id}
            for character_id, account_id in source.admission.party
        ]
        self.receipts = [
            {
                "event_key": "percedal-training:fight:44:admission",
                "payload": {
                    "kind": "percedal_training_fight_admission",
                    "admission": self.fight.percedal_training_admission,
                },
            },
            {
                "event_key": "fight:44",
                "payload": source.event | {"original_breeds": [2616, 2617]},
            },
        ]
        self.db = MagicMock()
        self.cycles = set(source.cycles)

        def execute(query, parameters):
            result = MagicMock()
            if query.startswith("SELECT event_key,payload"):
                result.fetchall.return_value = self.receipts
            elif query.startswith("SELECT definition_id"):
                result.fetchall.return_value = [
                    {"definition_id": quest}
                    for quest in parameters[1]
                    if quest in self.cycles
                ]
            return result

        self.db.execute.side_effect = execute
        self.store = MagicMock()
        self.store.now.return_value = datetime.fromtimestamp(
            fixture.NOW / 1000, tz=timezone.utc
        )

    def settle(self, character=None):
        return settlement.settle(
            self.db, self.store, character or self.character, self.fight, self.party
        )

    def test_owner_and_durable_admission_precede_all_journal_changes(self):
        with patch.object(settlement.storage, "load_locked") as load:
            self.assertIsNone(self.settle(self.character | {"account_id": 31}))
            self.db.execute.assert_not_called()
            self.receipts[0]["payload"] = {
                "admission": self.fight.percedal_training_admission
            }
            self.assertIsNone(self.settle())
            self.receipts[0]["payload"]["kind"] = "percedal_training_fight_admission"
            self.receipts[1]["payload"]["original_breeds"] = [2617]
            self.assertIsNone(self.settle())
            load.assert_not_called()

    def test_winner_without_native_opening_is_never_credited(self):
        self.fight.percedal_opening_summon["effect_id"] = 1
        with (
            patch.object(settlement.storage, "load_locked", return_value=self.state),
            patch.object(
                settlement.lifecycle, "_native", return_value={4024: self.definition}
            ),
            patch.object(settlement.storage, "record_event") as progress,
        ):
            self.assertIsNone(self.settle())
            progress.assert_not_called()

    def test_qualified_victory_completes_one_assignment_and_reserves_rewards_once(self):
        self.party.append({"character_id": 29, "account_id": 30})
        with (
            patch.object(settlement.storage, "load_locked", return_value=self.state),
            patch.object(
                settlement.lifecycle, "_native", return_value={4024: self.definition}
            ),
            patch.object(
                settlement.storage, "record_event", return_value=True
            ) as progress,
            patch.object(settlement.storage, "claim_reward") as reserve,
            patch.object(settlement.storage, "store") as persist,
            patch.object(
                settlement.service, "drain_rewards", return_value=[(12471, b"item")]
            ),
            patch.object(settlement.storage, "enqueue_notifications") as notify,
        ):
            result = self.settle()
            self.assertEqual(
                result["notification_key"], "percedal-training:4024:0:complete"
            )
            self.assertIn((12471, b"item"), result["packets"])
            written = persist.call_args.args[2]
            self.assertEqual(written["completed"], [4024])
            self.assertEqual(written["running"], [4025, 4026])
            self.assertEqual(written["objectives"], [8509])
            self.assertEqual(
                [entry.args[3:5] for entry in reserve.call_args_list],
                [("cycle:0", 7149), ("cycle:0", 7150)],
            )
            self.assertEqual(
                self.db.execute.call_args.args[1], (fixture.NOW, 10, [4024], 0)
            )
            self.cycles.remove(4024)
            self.assertIsNone(self.settle())
            self.assertEqual(reserve.call_count, 2)
            progress.assert_called_once()
            notify.assert_called_once()

    def test_mixed_original_group_can_close_two_assignments_from_one_opening(self):
        record = self.fight.percedal_training_admission
        record.update(
            quest_id=4025,
            matching_quest_ids=[4025, 4026],
            roster=[[-32, 2617], [-31, 2598]],
        )
        definitions = fixture.native_definitions()
        victory = self.receipts[1]["payload"]
        for killed, expected in (
            ([[-32, 2617], [-31, 2598]], [4025, 4026]),
            ([[-32, 2617]], [4026]),
            ([[-32, 2617], [-90, 2598]], []),
        ):
            with (
                self.subTest(killed=killed),
                patch.object(
                    settlement.storage, "load_locked", return_value=self.state
                ),
                patch.object(
                    settlement.lifecycle,
                    "_native",
                    side_effect=lambda _, ids: {
                        quest: definitions[quest] for quest in ids
                    },
                ),
                patch.object(
                    settlement.storage, "record_event", return_value=True
                ) as progress,
                patch.object(settlement.storage, "claim_reward") as reserve,
                patch.object(settlement.storage, "store") as persist,
                patch.object(settlement.service, "drain_rewards", return_value=[]),
                patch.object(settlement.storage, "enqueue_notifications") as notify,
            ):
                victory.update(
                    original_monsters=killed,
                    original_breeds=[breed for _, breed in killed],
                )
                result = self.settle()
                if not expected:
                    self.assertIsNone(result)
                    persist.assert_not_called()
                else:
                    self.assertEqual(persist.call_args.args[2]["completed"], expected)
                    notify.assert_called_once()
                    if len(expected) == 2:
                        self.assertEqual(
                            result["notification_key"],
                            "percedal-training:fight:44:complete",
                        )
                self.assertEqual(progress.call_count, len(expected))
                self.assertEqual(reserve.call_count, 2 * len(expected))
