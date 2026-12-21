"""Native control can change while ownership, publication and ACKs stay shared."""
from copy import deepcopy
import struct
import unittest
from unittest.mock import patch

from wakfu_server.combat_controller_registry import (
    apply_native_controller_transfer,
    initialize_controller_registry,
    register_native_controller,
    remove_native_controller_transfer,
)
from wakfu_server.combat_effective_control import effective_input_owner
from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_shared import Registry, Session, Transition
from wakfu_server.combat_state import Actor, Fight


class SharedNativeControlTests(unittest.TestCase):
    def setUp(self):
        self.owner = Session(3, 7, "owner", 1134, 0)
        self.registry = Registry(lambda session: session == self.owner)
        player = Actor(7, 0, (0, 0, 0), 60, 6, 3, 10, 1, 3, True)
        npc = Actor(-7, 1, (1, 0, 0), 20, 6, 3, 5, 1)
        fight = Fight(
            77,
            [player, npc],
            {player.position, npc.position},
            {0: {player.position}, 1: {npc.position}},
        )
        initialize_controller_registry(fight)
        for actor in fight.actors.values():
            register_native_controller(
                fight, actor.id, team=actor.team, controller_id=actor.id
            )
            actor.native_controlled_by_ai = not actor.controlled
        self.shared = self.registry.register(
            fight, self.owner, runtime=RuntimeMessages(fight)
        )
        fight.ready(self.owner.account_id)
        self.assertEqual(fight.current.id, 7)

    def take_over(self):
        fight = self.shared.fight
        previous = apply_native_controller_transfer(
            fight, -7, 7, use_current_controller=False
        )
        self.assertIsNone(effective_input_owner(fight, fight.current))
        self.assertTrue(fight.current.controlled)
        self.assertEqual(fight.current.owner_id, 3)
        return previous

    def server(self, operation):
        return self.registry.execute_server(
            77,
            self.shared.fight.current.id,
            operation,
            expected_sequence=self.shared.sequence,
        )

    def test_prepared_action_uses_live_control_and_returns_input_to_owner(self):
        shared = self.shared
        with self.assertRaisesRegex(ValueError, "Not current server-controlled"):
            self.server(lambda *_: self.fail("Server bypassed player control"))
        previous = self.take_over()
        with self.assertRaisesRegex(ValueError, "Foreign/dead"):
            self.registry.execute(77, self.owner, 7, lambda *_: self.fail())

        private = deepcopy(shared.runtime)
        private.fight.current.ap -= 2
        transition = Transition(private.fight, private, ((12873, b"action"),))
        self.registry.execute_prepared_server(
            77, 7, transition, expected_sequence=shared.sequence
        )
        self.assertEqual(shared.fight.current.ap, 4)
        self.assertEqual(
            self.registry.drain(77, self.owner)[0].packets, transition.packets
        )

        stale = deepcopy(transition)
        remove_native_controller_transfer(shared.fight, 7, previous_ai=previous)
        with self.assertRaisesRegex(ValueError, "Not current server-controlled"):
            self.registry.execute_prepared_server(
                77, 7, stale, expected_sequence=shared.sequence
            )
        self.registry.execute(77, self.owner, 7, lambda fight, runtime: [])
        self.assertEqual(effective_input_owner(shared.fight, shared.fight.current), 3)

    def test_server_end_restores_control_once_and_releases_the_real_ack(self):
        previous = self.take_over()
        ended = []

        def expire(fight, *, actor_id, action_id):
            ended.append(actor_id)
            candidate = deepcopy(fight)
            remove_native_controller_transfer(candidate, actor_id, previous_ai=previous)
            return candidate, []

        shared = self.shared
        shared.runtime.turn_end_provider = expire
        self.server(lambda fight, runtime: runtime.end_server_turn(7, fight.turn_id))
        self.assertEqual(ended, [7])
        self.assertEqual(shared.fight.current.id, -7)
        self.assertEqual(effective_input_owner(shared.fight, shared.fight.actors[7]), 3)
        self.assertEqual(shared.ack.turn, 1)
        self.assertTrue(
            self.registry.acknowledge(
                77,
                self.owner,
                struct.pack(">i", 1),
                lambda fight, runtime, body: runtime.acknowledge_turn(body),
            )
        )
        self.assertIsNone(shared.runtime.awaiting_ack)
        self.assertIsNone(shared.ack.turn)

    def test_human_controlled_npc_and_automatic_pass_use_separate_routes(self):
        fight = self.shared.fight
        fight.end_turn(3, 7, fight.current.turn_count)
        self.assertEqual(fight.current.id, -7)
        fight.current.native_controlled_by_ai = False
        apply_native_controller_transfer(fight, 7, -7, use_current_controller=False)
        self.assertEqual(effective_input_owner(fight, fight.current), 3)
        with self.assertRaisesRegex(ValueError, "Not current server-controlled"):
            self.server(lambda *_: self.fail("Server bypassed the current controller"))
        remove_native_controller_transfer(fight, -7, previous_ai=False)
        with patch(
            "wakfu_server.combat_automatic_npc_turn.requires_automatic_npc_turn_end",
            return_value=True,
        ):
            self.server(
                lambda candidate, runtime: runtime.end_automatic_npc_turn(
                    -7, candidate.turn_id
                )
            )
        self.assertEqual(self.shared.fight.current.id, 7)
        self.assertEqual(self.shared.ack.turn, 2)
