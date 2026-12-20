"""A queued spell can arrive before the client finishes its victory animation."""

import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session_combat_actions import CombatActionsMixin
from wakfu_server.combat_results import finish_messages
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_session_adapter import CombatSessionAdapter
from wakfu_server.combat_shared import Registry, Session
from wakfu_server.combat_state import Actor, Fight


class TerminalCastFeedbackTests(unittest.TestCase):
    def setUp(self):
        session = Session(1, 10, "owner", 891, 9)
        adapter = CombatSessionAdapter(None)
        adapter.registry = Registry(lambda current: current == session)
        cells = [(0, 0, 0), (1, 0, 0)]
        fight = Fight(
            99,
            [
                Actor(10, 0, cells[0], 60, 6, 3, 100, 1, 1, True),
                Actor(-20, 1, cells[1], 12, 4, 2, 10, 1),
            ],
            cells,
            {0: {cells[0]}, 1: {cells[1]}},
        )
        self.shared = adapter.registry.register(
            fight, session, runtime=RuntimeMessages(fight)
        )
        self.shared.fight.ready(1)
        self.handler = CombatActionsMixin()
        self.handler.runtime = SimpleNamespace(
            COMBAT_SESSIONS=adapter,
            record=Mock(),
            send=Mock(),
            wire=SimpleNamespace(chat=Mock(return_value=b"notice")),
        )
        self.handler.state = SimpleNamespace(
            character={"id": 10},
            combat_session=session,
            connection=object(),
            service="world",
            fight=self.shared.fight,
            fight_messages=self.shared.runtime,
        )
        self.handler.refresh_shared_combat = Mock(return_value=self.shared)
        self.handler.complete_test_fight = Mock()

    def publish(self):
        session = self.handler.state.combat_session
        adapter = self.handler.runtime.COMBAT_SESSIONS
        fight = self.shared.fight
        fight.apply_damage(10, -20, 12)
        metadata = {
            10: dict(kind="player", account_id=1, name="Owner", breed=19, is_male=True),
            -20: dict(kind="monster", ref=5525),
        }
        frames = finish_messages(
            self.shared.runtime,
            metadata,
            duration_ms=6000,
            fight_instance_id=fight.id,
            initiator_id=10,
        )
        adapter.settle_finished(session, fight.id, lambda _: {1: frames})
        adapter.drain(session, fight.id)

    def cast(
        self, *, reason="Not current owned turn", toast=True, actor=10, malformed=False
    ):
        handler = self.handler
        body = struct.pack(">qqiih", actor, (10 << 32) | 5567, 1, 0, 0)
        handler.state.body = body[:-1] if malformed else body
        runtime = handler.runtime
        runtime.send.reset_mock()
        runtime.record.reset_mock()
        before = (
            self.shared.sequence,
            tuple(self.shared.fight.events),
            self.shared.runtime.action_id,
        )
        with patch("wakfu_server.combat_server_spell.prepare_server_spell") as prepare:
            self.assertEqual(handler.handle_spell_cast(), DispatchResult.CONTINUE)
            prepare.assert_not_called()
        handler.complete_test_fight.assert_not_called()
        runtime.record.assert_called_once()
        diagnostic = runtime.record.call_args.kwargs
        self.assertEqual(diagnostic["event"], "combat_cast_rejected")
        self.assertEqual(diagnostic["reason"], reason)
        self.assertEqual(diagnostic["actor_id"], None if malformed else actor)
        if toast:
            runtime.send.assert_called_once_with(
                handler.state.connection, "world", 674, b"notice"
            )
        else:
            runtime.send.assert_not_called()
        self.assertEqual(
            before,
            (
                self.shared.sequence,
                tuple(self.shared.fight.events),
                self.shared.runtime.action_id,
            ),
        )
        self.assertFalse(any(self.shared.outboxes.values()))

    def test_owner_cast_after_result_is_logged_without_an_extra_notice(self):
        self.publish()
        self.cast(toast=False)
        self.handler.runtime.wire.chat.assert_not_called()
        self.cast(actor=-20, reason="Foreign/dead combat actor")
        self.cast(malformed=True, reason="Invalid cpm payload length")

    def test_live_turn_and_unconfirmed_results_keep_normal_feedback(self):
        fight = self.shared.fight
        fight.turn_index = fight.order.index(-20)
        self.cast()
        fight.turn_index = fight.order.index(10)
        self.publish()
        [report, end] = self.shared.settlement_batches[1]
        self.shared.settlement_ready = False
        self.cast()
        self.shared.settlement_ready = True
        self.shared.settlement_batches[1] = (end,)
        self.cast()
        self.shared.settlement_batches[1] = (
            (report[0], struct.pack(">i", 98) + report[1][4:]),
            end,
        )
        self.cast()
