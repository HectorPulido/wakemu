"""A third AI escape can end the trial after the last player action was saved."""

import struct
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_native_order_trial_settlement import _DB, _Store, _finished_fight
from wakfu_server.achievements import native_order_trial_settlement as settlement
from wakfu_server.checkpoint_worker import CheckpointWorker
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_shared import Session, SharedFight
from wakfu_server.combat_terminal_retry import order_checkpoint_ready


def terminal_trial(**options):
    fight, proof, _ = _finished_fight(**options)
    owner = Session(
        proof.account_id, proof.owner_id, proof.generation, 885, proof.instance_id
    )
    shared = SharedFight(
        fight,
        885,
        owner.instance_id,
        RuntimeMessages(fight),
        participants={owner.account_id: owner},
        checkpoint_revision=7,
    )
    return shared, owner


class OrderTerminalCheckpointTests(unittest.TestCase):
    def test_third_escape_waits_for_scored_snapshot_without_another_client_packet(self):
        shared, owner = terminal_trial()
        fight = shared.fight
        self.assertEqual(fight.native_order_trial["state"]["strikes"], 3)
        self.assertEqual(fight.winner, 1)
        db = _DB(fight, checkpoint_status="active", checkpoint={"phase": "active"})
        rule = settlement.load_rule()
        with self.assertRaisesRegex(
            ValueError, "matching accepted terminal checkpoint"
        ):
            settlement.stage(db, _Store(), fight, rule)

        writing, release = Event(), Event()

        def commit(account, generation, frozen, prepared, **kwargs):
            self.assertEqual(
                (account, generation), (owner.account_id, owner.generation)
            )
            self.assertEqual(kwargs["expected_revision"], 7)
            writing.set()
            self.assertTrue(release.wait(5))
            db.checkpoint = prepared
            return 8

        store = SimpleNamespace(save_prepared=Mock(side_effect=commit))
        writer = CheckpointWorker(store, workers=1)
        try:
            self.assertFalse(order_checkpoint_ready(shared, owner, writer))
            self.assertTrue(writing.wait(5))
            self.assertFalse(order_checkpoint_ready(shared, owner, writer))
            release.set()
            self.assertTrue(writer.flush_fight(fight.id, timeout=5))
            self.assertTrue(order_checkpoint_ready(shared, owner, writer))
            self.assertEqual(shared.checkpoint_revision, 8)
            self.assertFalse(shared.checkpoint_terminal)
            store.save_prepared.assert_called_once()
            with patch(
                "wakfu_server.achievements.mission_toolkit.settle",
                return_value=[(13832, b"completed")],
            ) as deliver:
                result = settlement.stage(db, _Store(), fight, rule)
                self.assertEqual(result, {owner.account_id: [(13832, b"completed")]})
                self.assertEqual(
                    deliver.call_args.args[4:], ("scenario_completed", 14412)
                )
        finally:
            release.set()
            writer.close()

    def test_pending_ack_withdrawal_and_stale_owner_cannot_submit(self):
        shared, owner = terminal_trial()
        writer = Mock()
        shared.runtime.awaiting_ack = 17
        shared.ack.arm(17, [owner])
        self.assertFalse(order_checkpoint_ready(shared, owner, writer))
        shared.runtime.awaiting_ack = None
        self.assertFalse(order_checkpoint_ready(shared, owner, writer))
        self.assertTrue(shared.ack.accept(owner, struct.pack(">i", 17)))
        self.assertEqual(shared.ack.release(), 17)
        with self.assertRaisesRegex(ValueError, "current participant"):
            order_checkpoint_ready(shared, replace(owner, generation="stale"), writer)
        shared.runtime.abandon_owner = owner
        self.assertTrue(order_checkpoint_ready(shared, owner, writer))
        below, owner = terminal_trial(threshold=500)
        self.assertTrue(order_checkpoint_ready(below, owner, writer))
        writer.submit.assert_not_called()
