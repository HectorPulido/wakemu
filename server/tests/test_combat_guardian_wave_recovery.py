"""Reproduce the second native START wave and turn barrier of Rii fight 3091."""

import struct
import unittest
from copy import deepcopy
from unittest.mock import patch

from wakfu_server.combat_runtime_messages import RuntimeMessages
from wakfu_server.combat_state import Actor, Fight
from wakfu_server.combat_summon import SummonSpecification, fresh_summon_insertion
from wakfu_server.combat_summon_codec import summon_application
from wakfu_server.combat_timeline_snapshot import current_wire_turn, insert


class GuardianWaveRecoveryTests(unittest.TestCase):
    def test_second_wave_enters_once_after_restoring_the_guardian_turn(self):
        guardian = Actor(-200, 0, (-16, 0, 0), 500, 6, 0, 1000, 6)
        player = Actor(7, 1, (-10, 0, 2), 180, 6, 3, 100, 12, 1, True)
        waves = {
            1: ((61, (-11, 5, 0)), (63, (-16, -5, 0))),
            11: ((151, (-12, -4, 0)), (153, (-13, -2, 2))),
        }
        fight = Fight(
            3091,
            (guardian, player),
            {guardian.position, player.position}
            | {cell for wave in waves.values() for _, cell in wave},
            {0: {guardian.position}, 1: {player.position}},
        )
        fight.native_fight_model = 71
        fight.ready(1)
        fight.native_summon_registrations = {}
        fight.native_summon_creation_deliveries = {}
        births = []

        def start(candidate, *, actor_id, action_id):
            packets = []
            for i, (identity, cell) in enumerate(waves.get(candidate.turn_id, ())):
                self.assertEqual(actor_id, guardian.id)
                spec = SummonSpecification(5455 + i, 6, False, 3, 0, "caster", 1)
                order, index = fresh_summon_insertion(
                    candidate, spec, caster_id=actor_id, actor_id=identity
                )
                actor = Actor(identity, 0, cell, 10, 6, 3, 60, 6)
                actor.native_summon_source = {
                    "ref": spec.reference,
                    "caster_id": actor_id,
                }
                candidate.actors[identity] = actor
                candidate.order, candidate.turn_index = order, index
                insert(candidate, identity, order.index(identity))
                packet = summon_application(
                    candidate.id,
                    action_id,
                    uid=identity - 1,
                    base_uid=identity - 1,
                    effect_reference=409293 + 2 * i,
                    caster_id=actor_id,
                    cell=cell,
                    specification=spec,
                    actor_id=identity,
                    obstacle_index=6 + i,
                    properties=(15, 78),
                    timing_payload=b"",
                    container_type=1,
                    container_id=525467649,
                )
                candidate.native_summon_registrations[identity] = {
                    "actor_id": identity,
                    "fight_properties": frozenset((15, 78)),
                }
                candidate.native_summon_creation_deliveries[identity] = {
                    "opcode": packet[0],
                    "payload_hex": packet[1].hex(),
                }
                packets.append(packet)
                births.append(packet)
            return candidate, packets

        runtime = RuntimeMessages(fight, clock=lambda: 0.0, turn_start_provider=start)
        runtime.turn_started()
        # First summon dies on turn 4, the other on turn 10. The latter
        # removal and both new births share one transition into round 4.
        for turn, actor in enumerate((-200, 63, 61, 7, -200, 63, 7, -200, 63, 7), 1):
            self.assertEqual((fight.turn_id, fight.current.id), (turn, actor))
            if actor == player.id:
                if turn in (4, 10):
                    # Keep the real timeline removal and isolate QI retirement.
                    with patch(
                        "wakfu_server.combat_summon_retirement.settle_summon_retirements"
                    ):
                        fight.apply_effect_damage(
                            player.id, 61 if turn == 4 else 63, 10
                        )
                runtime.end_turn(1, actor, current_wire_turn(fight))
            else:
                runtime.end_server_turn(actor, turn)
            if turn != 10:
                runtime.acknowledge_turn(struct.pack(">i", turn))

        self.assertEqual(
            [r["actor_id"] for r in fight.native_timeline_removed], [61, 63]
        )
        self.assertEqual(fight.order, [-200, 153, 151, 7])
        self.assertEqual(runtime.awaiting_ack, 10)
        pending = list(runtime.pending)
        with self.assertRaisesRegex(ValueError, "Invalid or stale turn"):
            runtime.acknowledge_turn(struct.pack(">i", 9))
        self.assertEqual(list(runtime.pending), pending)
        recovering = deepcopy(runtime)
        restored = recovering.recover(1, struct.pack(">i", fight.id), now_ms=1000)
        self.assertIsNone(recovering.awaiting_ack)
        self.assertFalse(recovering.pending)
        self.assertEqual(
            (recovering.fight.turn_id, recovering.fight.current.id), (11, guardian.id)
        )
        with self.assertRaisesRegex(ValueError, "Invalid or stale turn"):
            recovering.acknowledge_turn(struct.pack(">i", 10))
        delivered = runtime.acknowledge_turn(struct.pack(">i", 10))
        self.assertEqual(len(births), 4)
        for name, packets in (
            ("queued", pending),
            ("acknowledged", delivered),
            ("recovery", restored),
        ):
            with self.subTest(stage=name):
                # coX may retain extra flushes around the replaced turn frames.
                self.assertEqual(
                    [op for op, _ in packets if op != 13420],
                    [12053, 13337, 12613, 12613, 13482],
                )
                self.assertEqual(
                    [op for op, _ in packets[:4]], [12053, 13420, 13337, 13420]
                )
                self.assertEqual([op for op, _ in packets[-3:]], [13420, 13482, 13420])
                # cvn restores BETWEEN with only the two existing fighters.
                # The two 307 actions insert the new wave after preparation.
                timeline = packets[0][1][15:]
                self.assertEqual(struct.unpack_from(">hiB", timeline), (4, 10, 2))
                for offset in (15, 32):
                    self.assertEqual(
                        struct.unpack_from(">bqq", timeline, offset), (2, -200, 7)
                    )
                for identity in (151, 153):
                    self.assertNotIn(struct.pack(">q", identity), timeline)
                self.assertEqual(
                    [b[8:] for op, b in packets if op == 12613],
                    [b[8:] for _, b in births[2:]],
                )
                for op, b in packets:
                    if op in (13337, 13482):
                        self.assertEqual(
                            struct.unpack_from(">q", b, 12)[0], guardian.id
                        )
        self.assertEqual((fight.turn_id, fight.current.id), (11, guardian.id))
        for actor in (-200, 153, 151):
            self.assertEqual(fight.current.id, actor)
            runtime.end_server_turn(actor, fight.turn_id)
            following = runtime.acknowledge_turn(
                struct.pack(">i", runtime.awaiting_ack)
            )
            self.assertFalse({12053, 12613}.intersection(op for op, _ in following))
        self.assertEqual((fight.turn_id, fight.current.id), (14, player.id))
