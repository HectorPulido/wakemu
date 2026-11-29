from contextlib import nullcontext
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import zinit_antidote_stage as stage


class SceneAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.actor = dict(
            id=39,
            account_id=21,
            map_id=1120,
            instance_id=0,
            x=5,
            y=4,
            z=4,
            quest_items=[dict(character_id=39, reference=21603, quantity=1)],
        )
        self.progress = dict(running=[3095], completed=[3094], objectives=[6937])
        self.db, self.store = Mock(), Mock()
        self.store.connection.return_value = nullcontext(self.db)
        self.store.character.return_value = self.actor
        self.db.execute.return_value.fetchone.return_value = dict(
            payload=dict(
                stage.SOURCE,
                character_id=39,
                account_id=21,
                kind="qualified_native_quest_conversation_v1",
            )
        )
        self.storage = self.enterContext(patch.object(stage.storage, "load_locked"))
        self.storage.side_effect = lambda *_: self.progress.copy()
        self.payment = self.enterContext(
            patch("wakfu_server.native_generic_rewards._payment")
        )
        self.payment.return_value = (
            self.actor,
            [(13879, b"inventory removal")],
            [dict(quest_item=True, reference=21603, consumed=1, character_id=39)],
        )
        self.idle = self.enterContext(patch("wakfu_server.simple_item_actions._idle"))
        self.settle = self.enterContext(patch.object(stage.mission_toolkit, "settle"))
        self.settle.side_effect = self.earn

    def earn(self, *_):
        self.progress["objectives"].append(6938)
        return [(13832, b"qualified objective")]

    def offer(self):
        return stage.offer(self.store, 21, "g1", self.actor, clock=lambda: 10)

    def finish(self, pending, *, now=94, callback=18386, generation="g1"):
        return stage.finish(
            self.store,
            21,
            generation,
            self.actor,
            pending,
            callback=callback,
            clock=lambda: now,
        )

    def test_offer_requires_received_potion_and_the_exact_paid_turnin(self):
        self.assertIsInstance(self.offer(), stage.Offer)
        self.assertEqual(
            stage.presentation_packet(),
            (13411, struct.pack(">BiiBq", 0, 18385, 2243, 1, stage.ACTOR)),
        )
        detail = self.db.execute.return_value.fetchone.return_value
        detail["payload"]["item_quantity"] = 3
        self.assertIsNone(self.offer())
        detail["payload"]["item_quantity"] = 4
        self.actor["quest_items"][0]["character_id"] = 45
        self.assertIsNone(self.offer())
        self.payment.assert_not_called()

    def test_early_foreign_stale_and_unsolicited_completion_never_debit(self):
        pending = self.offer()
        self.assertIsNone(self.finish(None))
        self.assertIsNone(self.finish(pending, now=93.99))
        self.assertIsNone(self.finish(pending, callback=18385))
        self.assertIsNone(self.finish(pending, generation="g2"))
        self.actor["instance_id"] = 14
        self.assertIsNone(self.finish(pending))
        self.payment.assert_not_called()
        self.settle.assert_not_called()

    def test_separate_offer_and_completed_timeline_debit_own_potion_once(self):
        pending = self.offer()
        packets = self.finish(pending, callback=None)
        self.assertEqual([opcode for opcode, _ in packets], [13411, 13879, 13832])
        self.store.lock_character.assert_called_once_with(
            self.db, 21, "g1", 39, selected=True
        )
        self.payment.assert_called_once_with(
            self.db, self.store, self.actor, dict(group_cod=21603, group_coe=1)
        )
        self.settle.assert_called_once_with(
            self.db,
            self.store,
            self.actor,
            stage.SETTLEMENT_TOKEN,
            "scenario_completed",
            18386,
        )
        self.assertEqual(self.finish(pending), [])
        self.payment.assert_called_once()

    def test_missing_toolkit_binding_cannot_commit_a_debit(self):
        pending = self.offer()
        self.settle.side_effect = None
        self.settle.return_value = []
        with self.assertRaisesRegex(ValueError, "published final objective"):
            self.finish(pending)

    def test_second_antidote_requires_its_own_receipt_and_completion_event(self):
        second = stage.SECOND
        self.actor["quest_items"][0]["reference"] = second.item
        self.progress = dict(running=[3235], completed=[3233], objectives=[6767])
        proof = self.db.execute.return_value.fetchone.return_value["payload"]
        proof.update(second.source)
        self.payment.return_value[2][0]["reference"] = second.item
        self.settle.side_effect = (
            lambda *_: self.progress["objectives"].append(6768) or []
        )

        self.assertIsNone(self.offer())
        pending = stage.offer(
            self.store, 21, "g1", self.actor, stage=second, clock=lambda: 10
        )
        self.assertEqual(pending.deadline, 71)
        self.assertIsNone(self.finish(pending, now=70.99, callback=18397))
        self.assertIsNone(self.finish(pending, now=71, callback=18386))
        self.payment.assert_not_called()
        self.assertEqual(
            stage.presentation_packet(second),
            (13411, struct.pack(">BiiBq", 0, 18396, 2243, 1, stage.ACTOR)),
        )
        self.finish(pending, now=71, callback=18397)
        self.payment.assert_called_once_with(
            self.db, self.store, self.actor, dict(group_cod=21695, group_coe=1)
        )
        self.settle.assert_called_once_with(
            self.db, self.store, self.actor, second.token, "scenario_completed", 18397
        )
        self.assertEqual(self.finish(pending, now=71, callback=18397), [])
