"""Placement loss and out-of-order native PvE returns at the live registry boundary."""

import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import test_combat_shared
import test_combat_pve_withdraw
from test_combat_command_recovery_registry import Store
from wakfu_server.application.session_combat import CombatSessionMixin
from wakfu_server.application.transport import AbortedNativeReturn
from wakfu_server.combat_command_recovery import take_cancelled
from wakfu_server.combat_session_adapter import CombatSessionAdapter
from wakfu_server.placement_deadline import Deadline


class SharedRecoveryTests(unittest.TestCase):
    def placement(self):
        t = test_combat_shared.SharedCombatTests()
        t.setUp()
        t.join()
        t.shared.runtime = None
        adapter = CombatSessionAdapter(None)
        adapter.registry = t.registry
        socket = CombatSessionMixin()
        socket.runtime = Mock(STORE=Store(), COMBAT_SESSIONS=adapter)
        socket.runtime.SPECTATORS.fights = {99: SimpleNamespace(revision=10)}
        socket.runtime.AbortedNativeReturn = AbortedNativeReturn
        socket.state = SimpleNamespace(
            fight=t.shared.fight,
            combat_session=t.one,
            DatabaseError=RuntimeError,
            PoolTimeout=TimeoutError,
            connection=object(),
            service="world",
            information=lambda text: (674, text.encode()),
        )
        socket.consume_command_combat_recovery = Mock()
        socket.publish_cancelled_group = Mock()
        return t, socket

    def test_expired_placement_retries_durable_cancellation_without_remote_ready(self):
        t, socket = self.placement()
        deadline = Deadline()
        deadline.start(99, 30000, 0)
        t.registry.disconnect(t.two)
        t.live.discard(t.two)
        self.assertTrue(deadline.take_expired(t.shared.fight, 30))
        adapter = socket.runtime.COMBAT_SESSIONS
        adapter.execute(
            t.one,
            99,
            10,
            lambda f, r: adapter.ready_transition(t.one, f, r, True, ()),
            require_turn=False,
        )
        socket.state.fight = t.shared.fight
        self.assertEqual(t.shared.fight.ready_owners, {1})
        self.assertFalse(deadline.take_expired(t.shared.fight, 40))
        self.assertFalse(deadline.poll_recovery(t.shared.fight, 39.9))
        with patch(
            "wakfu_server.combat_health.persist_aborted_shared_fight",
            side_effect=[ValueError("busy"), {10: {}, 20: {}}],
        ) as abort, patch(
            "wakfu_server.fight_checkpoint_store.snapshot", return_value={}
        ):
            self.assertTrue(deadline.poll_recovery(t.shared.fight, 40))
            self.assertTrue(socket.recover_stalled_placement())
            self.assertIs(t.registry.lookup_character(10), t.shared)
            self.assertIsNone(take_cancelled(t.registry, t.one))
            self.assertFalse(deadline.poll_recovery(t.shared.fight, 41))
            self.assertTrue(deadline.poll_recovery(t.shared.fight, 42))
            self.assertTrue(socket.recover_stalled_placement())
            self.assertEqual(abort.call_count, 2)
        self.assertEqual(t.shared.fight.ready_owners, {1})
        self.assertIsNone(t.shared.fight.winner)
        self.assertFalse(t.registry.fights)
        self.assertFalse(t.registry.by_actor)
        self.assertFalse(t.registry.join_aliases)
        self.assertIs(take_cancelled(t.registry, t.one), t.shared)
        self.assertIsNone(take_cancelled(t.registry, t.two))
        socket.publish_cancelled_group.assert_called_once_with(t.shared)
        socket.runtime.send.assert_called_once_with(
            socket.state.connection,
            "world",
            674,
            b"The fight was canceled because a participant disconnected "
            b"before they were ready. You can try again.",
        )
        terminal = socket.runtime.SPECTATORS.publish_terminal.call_args
        self.assertEqual(terminal.args, (99,))
        self.assertEqual(terminal.kwargs["revision"], 11)
        self.assertEqual(
            [p[0] for p in terminal.kwargs["event_packets"]], [12238, 13420]
        )
        socket.consume_command_combat_recovery.assert_called_once()

    def test_rejoin_during_checkpoint_or_full_disconnect_prevents_cancellation(self):
        t, socket = self.placement()
        t.registry.disconnect(t.two)
        t.live.discard(t.two)
        replacement = replace(t.two, generation="rejoined")

        def rejoin(*args, **kwargs):
            t.live.add(replacement)
            t.registry.takeover(99, replacement, lambda *_: [(12847, b"placement")])
            return True

        socket.runtime.CHECKPOINT_WRITER.flush_fight.side_effect = rejoin
        with patch("wakfu_server.combat_health.persist_aborted_shared_fight") as abort:
            self.assertFalse(socket.recover_stalled_placement())
            self.assertEqual(t.shared.connected, {1, 2})
            t.registry.disconnect(replacement)
            t.registry.disconnect(t.one)
            self.assertTrue(t.shared.disconnect_abort_pending)
            self.assertFalse(socket.recover_stalled_placement())
            self.assertIs(t.registry.lookup_character(10), t.shared)
            abort.assert_not_called()

    def test_ready_disconnected_owner_and_duel_do_not_cancel(self):
        t, socket = self.placement()
        t.registry.ready(99, t.two, True, lambda *_: [])
        t.registry.disconnect(t.two)
        self.assertFalse(socket.recover_stalled_placement())
        t.shared.fight.ready_owners.clear()
        t.shared.is_duel = True
        self.assertFalse(socket.recover_stalled_placement())
        socket.runtime.CHECKPOINT_WRITER.flush_fight.assert_not_called()

    def test_disconnect_ignores_unrelated_fight_and_retires_world_marker_alias(self):
        t, socket = self.placement()
        t.registry.ready(99, t.one, True, lambda *_: [])
        t.registry.ready(99, t.two, True, lambda *_: [])
        self.assertFalse(t.shared.join_aliases)
        self.assertFalse(t.registry.join_aliases)
        t.registry.fights[101] = SimpleNamespace(lock=None)
        self.assertEqual(t.registry.disconnect(t.one), [99])
        self.assertEqual(t.shared.connected, {2})

    def test_withdrawal_and_result_release_actors_in_either_order(self):
        for late in (True, False):
            for recovered in (True, False):
                with self.subTest(late=late, recovered=recovered):
                    w = test_combat_pve_withdraw.WithdrawalPlanTests()
                    w.setUp()
                    registry, shared, other = w.registry()
                    registry.withdraw_pve(
                        w.session, persist=lambda _: {"character": {"hp": 45}}
                    )

                    def finish_withdrawal():
                        if recovered:
                            new = replace(w.session, generation="new")
                            registry.live_session = lambda owner: owner in (other, new)
                            registry.recover_withdrawn_pve(
                                new, persist=lambda *_: {"hp": 45}
                            )
                        else:
                            registry.return_withdrawn_pve(
                                77, w.session, persist=lambda: {"hp": 45}
                            )

                    if not late:
                        finish_withdrawal()
                    shared.fight.phase = "finished"
                    shared.fight.winner = int(recovered)
                    registry.settle_finished(77, other, lambda _: {1: (), 2: ()})
                    registry.mark_returned(77, other)
                    if late:
                        self.assertIn(77, registry.fights)
                        finish_withdrawal()
                    self.assertEqual(shared.returned, {1, 2})
                    self.assertFalse(shared.connected)
                    self.assertFalse(registry.fights)
                    self.assertFalse(registry.by_actor)
                    self.assertFalse(registry.by_character)
                    new_fight = test_combat_shared.SharedCombatTests()
                    new_fight.setUp()
                    registry.register(new_fight.fight, shared.participants[1])
                    self.assertEqual(registry.by_actor[-200], 99)
