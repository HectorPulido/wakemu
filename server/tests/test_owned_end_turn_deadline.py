"""A mandatory NPC boundary can outlast the advisory decision budget."""

from copy import deepcopy
import unittest
from unittest.mock import patch

from tests.native_callback_handoff_fixture import NativeCallbackHandoffTests
from tests.native_oracle_fixture import NativeOracleTests
from wakfu_server import combat_ai_facing
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.wakia_bridge.wakfu_ai.native.native_commit_capability import (
    _WORLD_NATIVE_RUNNER,
    shared_native_turn,
)
from wakfu_server.wakia_bridge.wakfu_ai.native.native_deadline import bounded, check


class EndTurnDeadlineTests(unittest.TestCase):
    def test_only_owned_end_expiring_before_facing_finishes_as_fallback(self):
        fixture, original, decks = NativeCallbackHandoffTests().runtime_for()
        fight = original.fight
        actor = fixture.npc.id
        fight.order = [actor, fixture.pc.id]
        fight.turn_index = 0
        fight.turn_id = 1
        fight.native_start_event_delivered = True
        fixture.npc.turn_count = 1
        fixture.pc.turn_count = 0
        evidence = dict(
            actorId=actor,
            turnId=1,
            stateRevision=fight.sequence,
            visibleActorIds=[actor],
        )
        end = RuntimeMessages._end_owned
        orient = combat_ai_facing.apply
        reference = deepcopy(original)
        with patch(
            "wakfu_server.combat_runtime_messages.wall_time", return_value=1234.5
        ):
            expected = reference.end_server_turn(actor, 1)
            for mode in ("expired", "unowned", "after_facing", "timely"):
                with self.subTest(mode=mode):
                    runtime = deepcopy(original)
                    oracle = NativeOracleTests.oracle_for(
                        runtime,
                        fixture.character,
                        fixture.monster,
                        decks[fixture.character["id"]],
                    )
                    clock = [0]
                    calls = []
                    advice = []

                    def finish(candidate, current):
                        calls.append(current.id)
                        packets = end(candidate, current)
                        if mode in ("expired", "unowned"):
                            clock[0] = 11
                        return packets

                    def face(candidate, current, facing):
                        advice.append(facing)
                        packets = orient(candidate, current, facing)
                        if mode == "after_facing":
                            clock[0] = 11
                        return packets

                    def commit():
                        return oracle.commit(
                            {"type": "end_turn"},
                            stats_serializer=runtime.stats_serializer,
                            defensive_facing=evidence,
                        )

                    issuer = None if mode == "unowned" else _WORLD_NATIVE_RUNNER
                    with (
                        shared_native_turn(
                            runtime, (fight.id, actor, 1), 0, issuer=issuer
                        ),
                        patch.object(RuntimeMessages, "_end_owned", finish),
                        patch.object(combat_ai_facing, "apply", face),
                        bounded(10, clock=lambda: clock[0]),
                    ):
                        if mode in ("unowned", "after_facing"):
                            with self.assertRaises(TimeoutError):
                                commit()
                            self.assertIsNone(runtime.awaiting_ack)
                            self.assertFalse(runtime.pending)
                            self.assertEqual(runtime.fight.current.id, actor)
                        else:
                            packets = commit()
                            self.assertEqual(runtime.awaiting_ack, 1)
                            self.assertEqual(runtime.fight.current.id, fixture.pc.id)
                            if mode == "expired":
                                self.assertEqual(packets, list(expected))
                                self.assertEqual(runtime.pending, reference.pending)
                                self.assertEqual(runtime.action_id, reference.action_id)
                                with self.assertRaises(TimeoutError):
                                    check()
                    self.assertEqual(calls, [actor])
                    self.assertEqual(len(advice), 1)
                    self.assertEqual(advice[0] is None, mode == "expired")
