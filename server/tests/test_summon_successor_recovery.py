"""A lethal START callback can select the summon it has just created."""

from copy import deepcopy
import struct
import unittest

import test_combat_runtime_messages as fixtures
from wakfu_server.combat_recovery import timeline
from wakfu_server.combat_runtime_messages import RuntimeMessages


class SummonSuccessorRecoveryTests(unittest.TestCase):
    def pending_successor(self):
        fight, summon, _ = (
            fixtures.RuntimeMessageTests._initial_restore_with_innate_summon(1200)
        )
        birth = fight.native_summon_creation_deliveries[summon.id]
        packet = birth["opcode"], bytes.fromhex(birth["payload_hex"])
        fight.turn_id = 13
        fight.turn_index = fight.order.index(summon.id)
        runtime = RuntimeMessages(
            fight,
            turn_start_provider=lambda candidate, **_: (candidate, [packet]),
        )
        # Simulate the timeline restore requested after the old owner's death.
        # end_turn queues the yet unnumbered START batch behind the real ACK.
        runtime.native_initial_timeline_restore_pending = True
        runtime.pending = RuntimeMessages.turn_started.__wrapped__(
            runtime, arm_deadline=False
        )
        runtime.awaiting_ack = 12
        return runtime, packet

    def assert_birth_order(self, packets, actor_id):
        opcodes = [opcode for opcode, _ in packets]
        sequence = [12053, 12613, 13337, 13482]
        self.assertEqual([opcode for opcode in opcodes if opcode in sequence], sequence)
        for opcode in (13337, 13482):
            self.assertEqual(
                struct.unpack_from(">q", packets[opcodes.index(opcode)][1], 12)[0],
                actor_id,
            )
        state = packets[opcodes.index(12053)][1][15:]
        self.assertEqual(struct.unpack_from(">iB", state, 2), (12, 2))
        members = struct.unpack_from(">b", state, 15)[0]
        self.assertNotIn(actor_id, struct.unpack_from(">" + members * "q", state, 16))

    def test_birth_precedes_own_preparation_on_ack_and_recovery(self):
        runtime, _ = self.pending_successor()
        current = runtime.fight.current
        self.assert_birth_order(runtime.pending, current.id)
        retry = deepcopy(runtime)
        with self.assertRaises(ValueError):
            runtime.acknowledge_turn(struct.pack(">i", 11))
        self.assert_birth_order(
            runtime.acknowledge_turn(struct.pack(">i", 12)), current.id
        )
        recovered = retry.recover(1, struct.pack(">i", retry.fight.id), now_ms=100)
        self.assert_birth_order(recovered, current.id)
        self.assertIsNone(retry.awaiting_ack)
        self.assertEqual(retry.pending, [])
        self.assertEqual(retry.fight.turn_id, 13)

    def test_current_exclusion_requires_exact_pending_birth_and_successor(self):
        runtime, packet = self.pending_successor()
        fight = runtime.fight
        altered = (packet[0], packet[1] + b"\0")
        for pending, new_turn in (
            ([], True),
            ([altered], True),
            ([packet, packet], True),
            ([packet], False),
        ):
            with self.subTest(new_turn=new_turn, size=len(pending)):
                with self.assertRaisesRegex(ValueError, "Unverified initial summon"):
                    timeline(
                        fight,
                        deadline_ms=100,
                        new_turn=new_turn,
                        excluded_actor_ids=[fight.current.id],
                        pending_start_packets=pending,
                    )
