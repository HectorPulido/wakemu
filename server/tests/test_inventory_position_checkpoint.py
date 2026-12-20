"""Exercise checkout, commit and actual pre-dispatch inventory recovery in isolation."""

from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from psycopg_pool import PoolTimeout
from wakfu_server.application.session_inventory import InventorySessionMixin
from wakfu_server.application.session_protocol import ProtocolSessionMixin
from wakfu_server.position_buffer import PositionOwnerBusy, Positions
from wakfu_server.position_redis import RedisPositions


class Session(ProtocolSessionMixin, InventorySessionMixin):
    def active_private_session(self):
        return None


class InventoryPositionCheckpointTests(unittest.TestCase):
    def setUp(self):
        session = self.session = Session()
        session.state = SimpleNamespace(
            account_id=5,
            generation="lease",
            loaded=True,
            character=dict(id=7, x=44, inventory_items=[]),
            opcode=12804,
            fight=None,
            connection=object(),
            service="world",
        )
        session.runtime = Mock()
        session.runtime.STORE.connection.return_value = nullcontext(Mock())
        roster = dict(
            leader=dict(
                id=7,
                x=10,
                inventory_items=[dict(uid=99)],
                inventory_containers=[dict(uid=88)],
                quest_items=[],
            ),
            heroes=[dict(id=8)],
        )
        for target, output in (
            ("heroes.load_roster", roster),
            ("hero_wire.refresh", (13046, b"hero")),
            ("inventory_items.equipment_inventory", (13078, b"gear")),
            ("inventory_move.synchronization", (13713, b"bags")),
        ):
            self.enterContext(patch("wakfu_server." + target, return_value=output))
        self.move = self.enterContext(patch("wakfu_server.inventory_move.transfer"))

    def position_store(self, implementation):
        positions = implementation.__new__(implementation)
        positions.store = Mock()
        positions.observe = Mock()
        positions.has_dirty = Mock(return_value=True)
        positions.flush_barrier = Mock(side_effect=lambda **scope: nullcontext({5}))
        positions._ack_pending = Mock()
        positions._flush = Mock()
        self.session.runtime.flush_positions = positions.flush
        return positions

    def sent(self):
        return [call.args[2] for call in self.session.runtime.send.call_args_list]

    def test_checkout_timeout_repairs_owners_without_consuming_dirty_work(self):
        for implementation in (Positions, RedisPositions):
            with self.subTest(implementation=implementation):
                self.session.runtime.send.reset_mock()
                positions = self.position_store(implementation)
                positions.store.connection.side_effect = PoolTimeout()
                self.assertFalse(self.session.checkpoint_world_action())
                positions.store.connection.assert_called_once_with(timeout=0.25)
                positions._flush.assert_not_called()
                positions._ack_pending.assert_not_called()
                self.assertEqual(self.sent(), [674, 13713, 13046, 13078])
                character = self.session.state.character
                self.assertEqual(character["x"], 44)
                self.assertEqual(character["inventory_items"], [dict(uid=99)])
                self.move.assert_not_called()

    def test_timeout_during_commit_is_never_retried_as_checkout_contention(self):
        @contextmanager
        def transaction(**options):
            yield Mock()
            raise PoolTimeout("commit result unknown")

        positions = self.position_store(RedisPositions)
        positions.store.connection.side_effect = transaction
        positions._flush.side_effect = lambda db, commit, **scope: commit()
        self.session.state.opcode = 13130
        with self.assertRaisesRegex(PoolTimeout, "commit result unknown"):
            self.session.checkpoint_world_action()
        positions._flush.assert_called_once()
        positions.store.connection.assert_called_once()
        self.assertEqual(self.sent(), [])

    def test_busy_roster_retries_read_only_after_next_checkpoint(self):
        session = self.session
        session.runtime.flush_positions.side_effect = [PositionOwnerBusy(), 1, 0]
        session.runtime.STORE.connection.side_effect = [
            PoolTimeout(),
            nullcontext(Mock()),
        ]
        self.assertFalse(session.checkpoint_world_action())
        self.assertEqual(self.sent(), [674])
        session.state.opcode = 314
        self.assertTrue(session.checkpoint_world_action())
        self.assertTrue(session.checkpoint_world_action())
        self.assertEqual(self.sent(), [674, 13713, 13046, 13078])
        self.move.assert_not_called()

    def test_replacement_session_never_receives_previous_correction(self):
        session = self.session
        session.runtime.flush_positions.side_effect = [PositionOwnerBusy(), 1]
        session.runtime.STORE.connection.side_effect = PoolTimeout()
        self.assertFalse(session.checkpoint_world_action())
        session.state.generation = "replacement"
        self.assertTrue(session.checkpoint_world_action())
        self.assertEqual(self.sent(), [674])
        session.runtime.STORE.connection.assert_called_once()

    def test_move_based_on_uncorrected_slots_is_rejected_before_next_move(self):
        session = self.session
        session.runtime.flush_positions.side_effect = [PositionOwnerBusy(), 1, 0]
        session.runtime.STORE.connection.side_effect = [
            PoolTimeout(),
            nullcontext(Mock()),
        ]
        self.assertFalse(session.checkpoint_world_action())
        self.assertFalse(session.checkpoint_world_action())
        self.assertEqual(self.sent(), [674, 13713, 13046, 13078, 674])
        notices = session.runtime.wire.chat.call_args_list
        self.assertEqual(
            [(call.args[0]["name"], call.args[1]) for call in notices],
            [
                ("Local console", "Saving your position. Please try the action again."),
                (
                    "Local console",
                    "Wait for your bags to refresh, then move the item again.",
                ),
            ],
        )
        self.assertTrue(session.checkpoint_world_action())
        self.assertEqual(session.runtime.STORE.connection.call_count, 2)
        self.move.assert_not_called()
