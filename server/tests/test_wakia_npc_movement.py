"""Playback of committed NPC walks, including native queue boundaries."""

from copy import deepcopy
import struct
from types import SimpleNamespace
import unittest

from wakfu_server.combat_movement import movement
from wakfu_server.wakia_bridge.wakfu_ai.bridge.npc_movement import project_move


class NpcMovementTests(unittest.TestCase):
    def setUp(self):
        self.path = [(1, 3, 0), (2, 3, 1), (2, 4, 1)]
        self.actor = SimpleNamespace(
            id=-9, direction=3, position=self.path[-1], hp=10, controlled=False
        )
        self.fight = SimpleNamespace(
            id=85, current=self.actor, actors={-9: self.actor}, native_effect_areas={}
        )
        self.native = SimpleNamespace(action_id=8, fight=self.fight)
        self.packet = movement(85, 8, -9, self.path, 3)

    def test_preserves_walk_and_scopes_facing_in_a_separate_queue_group(self):
        self.fight.native_effect_areas = {
            1: dict(native_area_contract="faN", owner_id=-2),
            2: dict(native_area_contract="faY", owner_id=-9),
        }
        before = deepcopy(self.native)
        body = self.packet[1]
        fence = (13420, struct.pack(">i", 85))
        projected = project_move(self.native, body) + (fence,)
        self.assertEqual(
            projected,
            (
                (13624, body[:21] + b"\x01" + body[22:]),
                fence,
                (13494, struct.pack(">iiiqB", 85, 8, -1, -9, 3)),
                fence,
            ),
        )
        self.assertEqual(self.native, before)

    def test_leaves_special_or_unverified_walks_unchanged(self):
        body = self.packet[1]
        for other in (
            body[:21],
            body[:-1],
            body[:32],
            body + b"x",
            *(body[:21] + bytes((mode,)) + body[22:] for mode in range(1, 6)),
            movement(85, 8, -9, self.path, 3, parent_action_id=5)[1],
            movement(85, 8, -9, [(-1, 4, 1), self.path[-1]], 3)[1],
            movement(85, 8, -9, [(1, 4, 1), self.path[-1]], 3)[1],
            movement(85, 8, -9, self.path, 7)[1],
            movement(85, 8, -9, self.path[:2], 3)[1],
            movement(85, 9, -9, self.path, 3)[1],
            movement(85, 8, -8, self.path, 3)[1],
            movement(86, 8, -9, self.path, 3)[1],
        ):
            with self.subTest(other=other):
                self.assertEqual(project_move(self.native, other), ((13624, other),))

    def test_zero_edge_arrival_keeps_auras_facing_and_full_mp_payment(self):
        from wakfu_server.combat_native_action_ids import prepare_native_delivery
        from wakfu_server.combat_wire import actor_state
        from wakfu_server.wakia_bridge.wakfu_ai.bridge.npc_playback import project_walk

        path = [(-2, 3, 0), (-1, 3, 0), (0, 3, 0), *self.path]
        self.actor.mp = 7 - (len(path) - 1)
        self.native.expiration_runtime_factory = SimpleNamespace(
            characters={}, monsters={-9: {"ref": 2142}}
        )
        walk = movement(85, 8, -9, path, 3)
        fence = (13420, struct.pack(">i", 85))
        stats = struct.pack(">BHBiiii", 40, 1, 3, self.actor.mp, 0, 7, 0)
        refresh = (12873, actor_state(12873, 85, -9, stats))
        for locked, aura in ((True, False), (False, True), (True, True)):
            with self.subTest(locked=locked, aura=aura):
                self.actor.native_fight_property_counts = {51: 1} if locked else {}
                self.fight.native_effect_areas = {
                    n: dict(native_area_contract="faN", owner_id=-9)
                    for n in range(2)
                    if aura
                }
                before = deepcopy(self.native)
                packets = project_walk(self.native, -9, (walk, fence, refresh, fence))
                sent, last = prepare_native_delivery(
                    packets, fight_id=85, previous_id=71
                )
                prefix = movement(85, 72, -9, path, 3)[1]
                arrival = struct.pack(">iiiqBBiih", 85, 73, -1, -9, 3, 0, *path[-1])
                self.assertEqual(last, 73)
                self.assertEqual(
                    tuple(sent),
                    (
                        (13624, prefix[:21] + b"\x01" + prefix[22:]),
                        fence,
                        (13624, arrival),
                        fence,
                        refresh,
                        fence,
                    ),
                )
                self.assertEqual(self.native, before)
                single = movement(85, 8, -9, path[-2:], 3)
                projected = project_move(self.native, single[1])
                self.assertEqual(projected[0][1][22:], single[1][22:])
                self.assertEqual(projected[0][1][21], 1)
                self.assertEqual(
                    projected[2], (13624, single[1][:22] + single[1][-10:])
                )
                self.assertEqual(
                    project_move(self.native, projected[2][1]), (projected[2],)
                )

    def test_preserves_transport_unknown_area_and_visibility_callbacks(self):
        for key, value in (
            ("native_carrier_id", 1),
            ("native_carried_actor_id", 1),
            ("native_fight_properties", frozenset((5,))),
            ("native_fight_property_counts", {18: 1}),
            ("hp", 0),
        ):
            with self.subTest(key=key):
                runtime = deepcopy(self.native)
                setattr(runtime.fight.current, key, value)
                self.assertEqual(project_move(runtime, self.packet[1]), (self.packet,))
        for area in (dict(native_area_contract="faN"), {}, None):
            self.fight.native_effect_areas = {1: area}
            self.assertEqual(project_move(self.native, self.packet[1]), (self.packet,))
