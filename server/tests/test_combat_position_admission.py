"""Keep combat commands independent of exterior checkpoints."""

from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from wakfu_server.application.session_protocol import ProtocolSessionMixin
from wakfu_server.position_buffer import PositionOwnerBusy


class CombatPositionAdmissionTests(unittest.TestCase):
    def subject(self, opcode, *, in_fight=False, attempts=()):
        subject = ProtocolSessionMixin()
        subject.state = SimpleNamespace(
            character={"id": 71},
            opcode=opcode,
            fight=object() if in_fight else None,
            account_id=9,
            generation="lease",
            connection=object(),
            service="world",
            bag_session=None,
            ranch_session=None,
        )
        subject.runtime = SimpleNamespace(
            flush_positions=Mock(side_effect=attempts),
            POSITIONS=SimpleNamespace(account_barrier=Mock(return_value=nullcontext())),
            record=Mock(),
            send=Mock(),
            wire=SimpleNamespace(chat=Mock(return_value=b"retry")),
        )
        subject.refresh_world_interaction_position = Mock()
        return subject

    def test_combat_owned_packets_do_not_wait_for_exterior_position(self):
        for opcode in (12161, 12403, 12523, 12806, 12889, 13260, 13332, 13510, 13655):
            with self.subTest(opcode=opcode):
                subject = self.subject(
                    opcode, in_fight=True, attempts=[PositionOwnerBusy()]
                )
                self.assertTrue(subject.checkpoint_world_action())
                subject.runtime.flush_positions.assert_not_called()

    def test_dungeon_entry_and_fight_admission_retry_the_same_owner_once(self):
        for opcode in (12296, 13130, 13241, 13520):
            with self.subTest(opcode=opcode):
                subject = self.subject(opcode, attempts=[PositionOwnerBusy(), 0])
                self.assertTrue(subject.checkpoint_world_action())
                subject.runtime.POSITIONS.account_barrier.assert_called_once_with(
                    9, timeout=0.15
                )
                self.assertEqual(subject.runtime.flush_positions.call_count, 2)
                subject.runtime.send.assert_not_called()
                self.assertEqual(
                    subject.refresh_world_interaction_position.call_count,
                    opcode == 12296,
                )

    def test_persistent_contention_keeps_admission_fenced(self):
        subject = self.subject(
            13130, attempts=[PositionOwnerBusy(), PositionOwnerBusy()]
        )
        self.assertFalse(subject.checkpoint_world_action())
        subject.runtime.record.assert_called_once_with(
            event="request_position_busy", actor_id=71, opcode=13130
        )
        subject.runtime.send.assert_called_once()
