import struct
import unittest
from unittest.mock import MagicMock, patch

from wakfu_server import npc_world, osamosa_first_audience as audience, quest_npc


def resident_pose(body):
    length = struct.unpack_from(">H", body, 31)[0]
    return struct.unpack_from(">hiihqB", body, 33 + length)


class PublicAudienceTests(unittest.TestCase):
    def test_chapter_four_speakers_use_visible_idle_without_changing_signed_facing(
        self,
    ):
        contract = quest_npc._reviewed_source()
        for ref, x in ((5209, 1), (5210, -1)):
            with self.subTest(reference=ref):
                (source,) = (
                    p["row"]
                    for p in contract["placements"]
                    if p["row"]["actor_id"] == -2251799934990000 - ref
                )
                self.assertEqual((source["instance_id"], source["direction"]), (0, 4))
                row = dict(source, _quest_publication=(contract,))
                opcode, body = npc_world.spawn(row)
                self.assertEqual(opcode, 12608)
                self.assertEqual(resident_pose(body), (ref, x, -5, 0, 1289, 1))
                self.assertEqual(row["direction"], 4)


class FirstAudienceTests(unittest.TestCase):
    def setUp(self):
        self.store = MagicMock()
        self.owner = dict(
            id=1830, map_id=1289, instance_id=0, x=0, y=-2, z=1, direction=3
        )
        self.args = self.store, 1746, "lease"
        qualified = patch.object(
            audience, "_qualified", side_effect=lambda *args: args[-1]
        )
        qualified.start()
        self.addCleanup(qualified.stop)
        settle = patch.object(
            audience.mission_toolkit, "settle", return_value=((12345, b"credit"),)
        )
        self.settle = settle.start()
        self.addCleanup(settle.stop)
        self.pending, self.offer = audience.offer(*self.args, self.owner)

    def test_both_residents_face_their_idle_and_completion_restores_the_owner(self):
        self.assertEqual(self.pending.origin, (0, -2, 1))
        first, second, opening = self.offer
        for (opcode, body), ref, x in ((first, 5210, -1), (second, 5209, 1)):
            self.assertEqual(opcode, 12608)
            self.assertEqual(resident_pose(body), (ref, x, -5, 0, 1289, 1))
        self.assertEqual(struct.unpack_from(">BiiB", opening[1]), (0, 20941, 2422, 2))
        packets = audience.complete(*self.args, self.owner, self.pending, 20941)
        self.assertEqual(packets[0], audience.scenario_event(20942, 2422))
        self.assertEqual(packets[1][0], 12304)
        self.assertEqual(
            packets[2:],
            (
                (12345, b"credit"),
                (13259, struct.pack(">qiihBB", 1830, 0, -2, 1, 0, 0)),
            ),
        )

    def test_movement_and_settlement_packets_take_precedence_over_visual_return(self):
        for change in (dict(x=1), dict(y=-3), dict(z=0)):
            with self.subTest(change=change):
                packets = audience.complete(
                    *self.args, dict(self.owner, **change), self.pending, 20941
                )
                self.assertEqual(packets[2:], ((12345, b"credit"),))
        for opcode in (13259, 13530, 13974):
            with self.subTest(opcode=opcode):
                self.settle.return_value = ((opcode, b"transfer"),)
                packets = audience.complete(*self.args, self.owner, self.pending, 20941)
                self.assertEqual(packets[2:], ((opcode, b"transfer"),))
        self.settle.return_value = ()
        self.assertEqual(
            audience.complete(*self.args, self.owner, self.pending, 20941), ()
        )

    def test_invalid_callback_never_settles_or_repositions(self):
        for owner, generation, event in (
            (self.owner, "lease", 20942),
            (dict(self.owner, id=1831), "lease", 20941),
            (self.owner, "other", 20941),
            (dict(self.owner, instance_id=1), "lease", 20941),
        ):
            with self.subTest(owner=owner, generation=generation, event=event):
                self.assertEqual(
                    audience.complete(
                        self.store, 1746, generation, owner, self.pending, event
                    ),
                    (),
                )
        self.settle.assert_not_called()
