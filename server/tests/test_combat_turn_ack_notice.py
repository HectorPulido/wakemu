"""A stale client ACK can explain a stall but must never release a turn."""

import struct
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wakfu_server.application.session_combat_actions import CombatActionsMixin
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_session_adapter import CombatSessionAdapter
from wakfu_server.combat_shared import Registry, Session
from wakfu_server.combat_state import Actor, Fight


class TurnAckNoticeTests(unittest.TestCase):
    def encounter(self):
        first = Session(1, 10, "first", 1387, 0)
        second = Session(2, 20, "second", 1387, 0)
        adapter = CombatSessionAdapter(None)
        adapter.registry = Registry(lambda session: session in (first, second))
        fight = Fight(
            99,
            [
                Actor(10, 0, (0, 0, 0), 60, 6, 3, 100, 1, 1, True),
                Actor(153, 1, (4, 0, 0), 20, 4, 2, 1, 1),
            ],
            {(x, 0, 0) for x in range(5)},
            {0: {(0, 0, 0), (1, 0, 0)}, 1: {(4, 0, 0)}},
        )
        shared = adapter.registry.register(fight, first, runtime=RuntimeMessages(fight))
        adapter.registry.join(
            second,
            struct.pack(">qB", 10, 0),
            Actor(20, 0, (1, 0, 0), 60, 6, 3, 80, 1, 2, True),
            actor_payload=lambda *_: (b"stats", b"effects"),
            bootstrap_packets=lambda *_: [],
        )
        for session in (first, second):
            adapter.drain(session, fight.id)
            shared.fight.ready(session.account_id)
        # The server has prepared the next player. The native end marker still
        # belongs to the enemy summon, whose ID may also be positive.
        shared.fight.order = [153, 10, 20]
        shared.fight.turn_index = 1
        shared.fight.turn_id = 13
        shared.runtime.awaiting_ack = 12
        shared.ack.arm(12, (first, second))
        shared.reconnect_turn_end_packets = (
            (12502, struct.pack(">iiiqii", fight.id, 177, -1, 153, -1, 0)),
            (13420, struct.pack(">i", fight.id)),
        )
        handler = CombatActionsMixin()
        handler.runtime = SimpleNamespace(
            COMBAT_SESSIONS=adapter, send=Mock(), record=Mock()
        )
        handler.state = SimpleNamespace(
            account_id=1,
            character={"id": 10},
            combat_session=first,
            generation=first.generation,
            connection=object(),
            service="world",
            fight=shared.fight,
            fight_messages=shared.runtime,
            information=Mock(return_value=(349, b"notice")),
        )
        handler.refresh_shared_combat = Mock(return_value=shared)
        handler.drain_shared_combat = Mock()
        return handler, shared

    def receive(self, handler, counter=11, now=100):
        handler.state.body = (
            counter if isinstance(counter, bytes) else struct.pack(">i", counter)
        )
        with patch(
            "wakfu_server.application.session_combat_actions.time.monotonic",
            return_value=now,
        ):
            handler.handle_fight_ack_followup()

    def test_stalled_enemy_ack_reports_once_to_affected_owner_without_advancing(self):
        handler, shared = self.encounter()
        sequence = shared.sequence
        self.receive(handler)
        self.receive(handler, now=130)
        handler.warn_stalled_turn_ack(159.99)
        handler.runtime.send.assert_not_called()
        handler.warn_stalled_turn_ack(160)
        self.receive(handler, now=161)
        handler.warn_stalled_turn_ack(222)
        handler.state.information.assert_called_once()
        self.assertIn("reconnect", handler.state.information.call_args.args[0])
        handler.runtime.send.assert_called_once_with(
            handler.state.connection, "world", 349, b"notice"
        )
        notices = [
            call.kwargs
            for call in handler.runtime.record.call_args_list
            if call.kwargs["event"] == "combat_turn_ack_stalled"
        ]
        self.assertEqual(
            notices,
            [
                dict(
                    event="combat_turn_ack_stalled",
                    fight_id=99,
                    actor_id=10,
                    enemy_id=153,
                    expected=12,
                    received=11,
                    elapsed_ms=60000,
                )
            ],
        )
        self.assertEqual(shared.sequence, sequence)
        self.assertEqual((shared.fight.turn_id, shared.fight.current.id), (13, 10))
        self.assertEqual(shared.runtime.awaiting_ack, 12)
        self.assertEqual(shared.ack.turn, 12)
        self.assertEqual(shared.ack.received, set())
        self.assertEqual(shared.ack.expected, {1: "first", 2: "second"})
        self.assertFalse(any(shared.outboxes.values()))

    def test_valid_ack_while_other_owner_is_pending_suppresses_hint(self):
        handler, shared = self.encounter()
        self.receive(handler)
        self.receive(handler, 12, now=110)
        self.assertEqual(shared.ack.received, {1})
        self.receive(handler, 11, now=115)
        handler.warn_stalled_turn_ack(200)
        handler.runtime.send.assert_not_called()

    def test_missing_malformed_or_future_ack_does_not_trigger_hint(self):
        for body in (None, b"bad", -1, 0, 13):
            with self.subTest(body=body):
                handler, shared = self.encounter()
                if body is not None:
                    self.receive(handler, body)
                handler.warn_stalled_turn_ack(200)
                handler.runtime.send.assert_not_called()
                self.assertEqual(shared.ack.received, set())

    def test_stale_hint_rechecks_lease_barrier_and_enemy_role(self):
        for change in (
            "generation",
            "next turn",
            "duel",
            "ally",
            "controlled",
            "reconnecting",
        ):
            with self.subTest(change=change):
                handler, shared = self.encounter()
                self.receive(handler)
                if change == "generation":
                    handler.state.generation = "replacement"
                elif change == "next turn":
                    shared.ack.cancel_for_recovery()
                    shared.ack.arm(13, shared.participants.values())
                    shared.runtime.awaiting_ack = 13
                elif change == "duel":
                    shared.is_duel = True
                elif change == "ally":
                    shared.fight.actors[153].team = 0
                elif change == "controlled":
                    shared.fight.actors[153].controlled = True
                    shared.fight.actors[153].owner_id = 2
                else:
                    shared.pending_world_recoveries[1] = object()
                handler.warn_stalled_turn_ack(160)
                handler.runtime.send.assert_not_called()
