"""Keep combat commands independent of exterior checkpoints."""

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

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

    def test_return_language_announcements_leave_position_fence_for_world_ready(self):
        subject = self.subject(12925, attempts=[PositionOwnerBusy(), 0])
        subject.state.loaded = True
        for opcode in (12925, 13003, 12010):
            subject.state.opcode = opcode
            self.assertTrue(subject.checkpoint_world_action())
        subject.runtime.flush_positions.assert_not_called()
        subject.runtime.send.assert_not_called()
        subject.runtime.record.assert_not_called()

        subject.state.opcode = 14689
        self.assertTrue(subject.checkpoint_world_action())
        self.assertEqual(subject.runtime.flush_positions.call_count, 2)
        subject.runtime.record.assert_not_called()
        subject.runtime.send.assert_not_called()

    def test_language_announcement_still_repairs_pending_inventory(self):
        subject = self.subject(13003, attempts=[0])
        subject.state.loaded = True
        subject.state.pending_inventory_refresh = (9, "lease", 71)
        subject.restore_rejected_inventory_move = Mock()
        self.assertTrue(subject.checkpoint_world_action())
        subject.runtime.flush_positions.assert_called_once_with(
            account_id=9, generation="lease", character_id=71
        )
        subject.restore_rejected_inventory_move.assert_called_once_with()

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

    def test_walk_on_portal_retries_only_the_busy_account_lock_before_dispatch(self):
        @contextmanager
        def checkpoint_lock(acquired):
            if not acquired:
                raise PositionOwnerBusy("still acknowledging the previous walk")
            yield

        scope = call(account_id=9, generation="lease", character_id=71)
        wait = call(9, timeout=0.15)
        for opcode, in_fight, locks, flushes, admitted in (
            (12296, False, [False, True], [PositionOwnerBusy(), 0], True),
            (12296, False, [False, False], [PositionOwnerBusy()], False),
            (12296, False, [True], [PositionOwnerBusy(), PositionOwnerBusy()], False),
            (12296, True, [False], [PositionOwnerBusy()], False),
            (13130, False, [False], [PositionOwnerBusy()], False),
        ):
            with self.subTest(opcode=opcode, fight=in_fight, locks=locks):
                subject = self.subject(opcode, in_fight=in_fight, attempts=flushes)
                barrier = subject.runtime.POSITIONS.account_barrier
                barrier.side_effect = [checkpoint_lock(acquired) for acquired in locks]
                self.assertIs(subject.checkpoint_world_action(), admitted)
                self.assertEqual(barrier.call_args_list, [wait] * len(locks))
                self.assertEqual(
                    subject.runtime.flush_positions.call_args_list,
                    [scope] * len(flushes),
                )
                self.assertEqual(
                    subject.refresh_world_interaction_position.call_count, int(admitted)
                )
                self.assertEqual(subject.runtime.send.call_count, int(not admitted))
