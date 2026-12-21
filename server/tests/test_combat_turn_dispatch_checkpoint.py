"""Ready and turn ACK reuse only their own successful shared checkpoint."""

from copy import copy
from threading import RLock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from wakfu_server.application.session_combat import CombatSessionMixin
from wakfu_server.combat_checkpoint_publication import CheckpointPublication


class TurnDispatchCheckpointTests(unittest.TestCase):
    def session(self, opcode=13510):
        fight = SimpleNamespace(id=77, phase="active", turn_id=4)
        runtime = SimpleNamespace(awaiting_ack=None, pending=[])
        shared = SimpleNamespace(
            fight=fight,
            runtime=runtime,
            lock=RLock(),
            sequence=12,
            checkpoint_revision=3,
            checkpoint_terminal=False,
        )
        session = CombatSessionMixin()
        session.state = SimpleNamespace(
            fight=fight,
            fight_messages=runtime,
            checkpoint_id=fight.id,
            checkpoint_terminal=False,
            account_id=1,
            generation="current",
            combat_session=SimpleNamespace(character_id=9),
            active_request=SimpleNamespace(opcode=opcode),
        )
        session.runtime = SimpleNamespace(
            COMBAT_SESSIONS=SimpleNamespace(
                registry=SimpleNamespace(lookup=Mock(return_value=shared))
            ),
            CHECKPOINT_WRITER=SimpleNamespace(
                terminal_pending=lambda _: False,
                submit=Mock(
                    return_value=dict(sequence=43, terminal=False, replay=False)
                ),
            ),
            CHECKPOINTS=SimpleNamespace(save=Mock(side_effect=[4, 5])),
            record=Mock(),
        )
        session.drain_shared_combat = Mock()
        return session, shared, session.runtime.CHECKPOINT_WRITER.submit

    def test_ready_and_ack_drain_twice_but_reuse_only_one_submit(self):
        for opcode in (12523, 13510):
            with self.subTest(opcode=opcode):
                session, shared, submit = self.session(opcode)
                session.checkpoint_fight(accepted_publication=True)
                self.assertEqual(session.drain_shared_combat.call_count, 1)
                submit.assert_called_once()
                self.assertIs(submit.call_args.args[0], shared)
                self.assertEqual(submit.call_args.args[1:], (1, "current"))
                session.checkpoint_fight(dispatch_tail=True)
                self.assertEqual(session.drain_shared_combat.call_count, 2)
                submit.assert_called_once()
                session.checkpoint_fight(dispatch_tail=True)
                self.assertEqual(submit.call_count, 2)

    def test_tail_rechecks_the_publication_after_draining(self):
        for change in (
            "sequence",
            "fight",
            "runtime",
            "turn",
            "phase",
            "ack",
            "pending",
            "combat_session",
            "account_id",
            "generation",
            "active_request",
        ):
            with self.subTest(change=change):
                session, shared, submit = self.session()
                session.checkpoint_fight(accepted_publication=True)

                def publish():
                    if change == "sequence":
                        shared.sequence += 1
                    elif change == "fight":
                        shared.fight = session.state.fight = copy(shared.fight)
                    elif change == "runtime":
                        shared.runtime = session.state.fight_messages = copy(
                            shared.runtime
                        )
                    elif change == "turn":
                        shared.fight.turn_id += 1
                    elif change == "phase":
                        shared.fight.phase = "finished"
                    elif change == "ack":
                        shared.runtime.awaiting_ack = 4
                    elif change == "pending":
                        shared.runtime.pending.append((13482, b"turn"))
                    elif change == "combat_session":
                        session.state.combat_session = copy(
                            session.state.combat_session
                        )
                    elif change == "account_id":
                        session.state.account_id += 1
                    elif change == "generation":
                        session.state.generation = "next"
                    else:
                        session.state.active_request = SimpleNamespace(opcode=13510)

                session.drain_shared_combat.side_effect = publish
                session.checkpoint_fight(dispatch_tail=True)
                self.assertEqual(session.drain_shared_combat.call_count, 2)
                self.assertEqual(submit.call_count, 2)

    def test_rejection_and_replay_do_not_authorize_skipping_the_tail(self):
        for first in (
            ValueError("writer ownership changed"),
            dict(sequence=42, terminal=True, replay=True),
        ):
            with self.subTest(first=first):
                session, _, submit = self.session()
                submit.side_effect = [first, submit.return_value]
                session.checkpoint_fight(accepted_publication=True)
                session.checkpoint_fight(dispatch_tail=True)
                self.assertEqual(submit.call_count, 2)

    def test_normal_logout_and_terminal_writes_are_independent(self):
        for kwargs in (
            {},
            {"deliver": False},
            {"status": "aborted"},
            {"status": "ended"},
        ):
            with self.subTest(kwargs=kwargs):
                session, _, submit = self.session()
                session.checkpoint_fight(accepted_publication=True)
                session.checkpoint_fight(**kwargs)
                self.assertEqual(submit.call_count, 2)
                self.assertEqual(
                    submit.call_args.kwargs["status"], kwargs.get("status")
                )
                self.assertEqual(
                    session.drain_shared_combat.call_count,
                    1 if "deliver" in kwargs else 2,
                )

    def test_unaudited_opcodes_and_calls_do_not_issue_a_receipt(self):
        for opcode, accepted in ((13260, True), (12523, False)):
            with self.subTest(opcode=opcode):
                session, _, submit = self.session(opcode)
                session.checkpoint_fight(accepted_publication=accepted)
                session.checkpoint_fight(dispatch_tail=True)
                self.assertEqual(submit.call_count, 2)

    def test_rift_tail_always_saves_synchronously(self):
        for persisted in (False, True):
            with self.subTest(persisted=persisted):
                session, shared, submit = self.session()
                shared.fight.rift_wave_state = {}
                if persisted:
                    shared.checkpoint_publication = CheckpointPublication(
                        shared.fight,
                        shared.runtime,
                        shared.checkpoint_revision,
                        shared.sequence,
                    )
                session.checkpoint_fight(accepted_publication=True)
                session.checkpoint_fight(dispatch_tail=True)
                self.assertEqual(session.drain_shared_combat.call_count, 2)
                self.assertEqual(shared.checkpoint_revision, 4 if persisted else 5)
                submit.assert_not_called()
