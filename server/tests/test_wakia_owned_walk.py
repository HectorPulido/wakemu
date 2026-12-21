"""A private NPC commit may share its walk fork, never its live baseline."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from tests.native_callback_handoff_fixture import NativeCallbackHandoffTests
from tests.native_oracle_fixture import NativeOracleTests
from wakfu_server.wakia_bridge.wakfu_ai.native import native_oracle
from wakfu_server.wakia_bridge.wakfu_ai.native.native_commit_capability import (
    _WORLD_NATIVE_RUNNER,
    shared_native_turn,
)


class OwnedWalkTests(TestCase):
    def test_private_walk_forks_once_and_discards_failed_delivery(self):
        fixture, runtime, decks = NativeCallbackHandoffTests().runtime_for()
        fight, npc = runtime.fight, fixture.npc
        fight.order = [npc.id, fixture.pc.id]
        fight.turn_index = 0
        fight.turn_id = npc.turn_count = 1
        fight.native_start_event_delivered = True
        fixture.pc.turn_count = 0
        oracle = NativeOracleTests.oracle_for(
            runtime,
            fixture.character,
            fixture.monster,
            decks[fixture.pc.id],
            flags=dict(native_area_callbacks=True),
        )
        target = min(
            cell
            for origin, cell in fight.edges
            if origin == npc.position
            and cell != fixture.pc.position
            and cell in fight.walkable
        )
        action = dict(type="move", path=[list(target)])
        initial = (npc.position, npc.mp, fight.sequence, runtime.action_id)
        copies = []

        def capture(value, *args, **kwargs):
            result = deepcopy(value, *args, **kwargs)
            if value is runtime:
                copies.append(result)
            return result

        def fail_after_walk(candidate, **kwargs):
            self.assertIsNot(candidate.fight, fight)
            self.assertEqual(candidate.fight.current.position, target)
            raise ValueError("failed delivery")

        with patch.object(native_oracle, "deepcopy", capture):
            oracle.preview(runtime, action)
            self.assertEqual(len(copies), 1)
            for issuer, expected in ((None, 2), (_WORLD_NATIVE_RUNNER, 1)):
                copies.clear()
                with (
                    shared_native_turn(
                        runtime, (fight.id, npc.id, 1), 0, issuer=issuer
                    ),
                    patch(
                        "wakfu_server.combat_death.newly_registered_death_messages",
                        fail_after_walk,
                    ),
                    self.assertRaisesRegex(ValueError, "failed delivery"),
                ):
                    oracle.commit(action, stats_serializer=runtime.stats_serializer)
                self.assertEqual(len(copies), expected)
                self.assertIs(runtime.fight, fight)
                self.assertEqual(
                    (npc.position, npc.mp, fight.sequence, runtime.action_id), initial
                )
            copies.clear()
            with shared_native_turn(
                runtime, (fight.id, npc.id, 1), 0, issuer=_WORLD_NATIVE_RUNNER
            ):
                packets = oracle.commit(
                    action, stats_serializer=runtime.stats_serializer
                )
            self.assertEqual(len(copies), 1)
            self.assertEqual(packets[0][0], 13624)
            self.assertEqual(runtime.fight.current.position, target)
            self.assertLess(runtime.fight.current.mp, initial[1])
