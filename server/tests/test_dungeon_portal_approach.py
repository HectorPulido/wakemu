"""The paired Riktus portals have a real Door within the second room."""

from copy import deepcopy
import struct
import unittest
from unittest.mock import patch

from wakfu_server import (
    dungeon_native_flow,
    dungeon_object_states,
    dungeon_physical_doors,
)


def riktus_stairs():
    # Smaller slice of the published v4 topology. The Door object has z=0,
    # but its single native physical surface is the approach step at z=2.
    floor, stair, portal = [72, -57, 0], [72, -58, 2], [72, -59, 4]
    arrival, back = [163, -137, -1], [163, -136, 0]
    return dict(
        policy=dungeon_native_flow.MIXED_POLICY,
        asset_map_id=1249,
        rooms=[
            dict(order=1, cells=[[0, 0, 0]]),
            dict(order=2, cells=[floor, stair, portal, [73, -58, 2]]),
            dict(order=3, cells=[arrival, back]),
        ],
        doors=[
            dict(
                source_room=2,
                destination_room=3,
                source_id=31401,
                destination_id=3949,
                source_position=portal,
                native_approach_cells=[portal],
                destination_position=arrival,
            ),
            dict(
                source_room=3,
                destination_room=2,
                source_id=31402,
                destination_id=3950,
                source_position=back,
                native_approach_cells=[back],
                destination_position=stair,
            ),
        ],
        physical_doors=[],
        physical_exit_objects=[],
        unresolved_native_elements=[
            dict(
                kind="physical_gate", regions=[], source_id=31788, position=[72, -58, 0]
            ),
            dict(
                kind="physical_gate", regions=[], source_id=31789, position=[73, -58, 0]
            ),
            dict(
                kind="uncontrolled_native_hidden_annex",
                source_id=31404,
                position=[70, -47, 0],
            ),
        ],
        exploration_geometry=dict(
            cells=[floor, stair, portal, arrival, back],
            edges=[[floor, stair], [stair, portal], [arrival, back]],
        ),
    )


class PortalApproachTests(unittest.TestCase):
    def test_victory_and_rehydration_open_only_the_mandatory_stair(self):
        from wakfu_server import generic_transports

        topology = riktus_stairs()
        original = deepcopy(topology)
        sources = [generic_transports.source(1249, i) for i in (31401, 31402)]
        with patch.object(generic_transports, "_CATALOG", sources):
            for room, completed in ((2, False), (3, False), (3, True)):
                packets = dungeon_native_flow.packets(
                    topology,
                    map_id=1249,
                    instance_id=91,
                    unlocked_room=room,
                    completed=completed,
                )
                states = {
                    struct.unpack_from(">q", b)[0]: b[10:]
                    for op, b in packets
                    if op == 12344
                }
                self.assertEqual(set(states), {31401, 31402, 31788})
                self.assertEqual(
                    states[31788],
                    dungeon_object_states.physical_door_payload(opened=room == 3),
                )
                self.assertEqual(
                    states[31401],
                    dungeon_object_states.state_payload(
                        visible=room == 3,
                        usable=room == 3,
                    ),
                )
        projected = dungeon_native_flow._portal_approach_gates(topology)
        self.assertEqual(
            dungeon_physical_doors.blocked_cells(projected, 2), {(72, -58, 2)}
        )
        self.assertFalse(dungeon_physical_doors.blocked_cells(projected, 3))
        self.assertEqual(topology, original)

    def test_no_release_without_exact_native_pair_and_single_ingress(self):
        for change in (
            "missing",
            "wrong_room",
            "landing",
            "alternate",
            "annex",
            "position",
        ):
            topology = riktus_stairs()
            if change == "missing":
                topology["doors"].pop()
            elif change == "wrong_room":
                topology["doors"][1]["destination_room"] = 1
            elif change == "landing":
                topology["doors"][1]["destination_position"] = [72, -58, 0]
            elif change == "alternate":
                topology["exploration_geometry"]["edges"].append(
                    [[73, -58, 2], [72, -59, 4]]
                )
            elif change == "annex":
                topology["unresolved_native_elements"][0][
                    "kind"
                ] = "uncontrolled_native_hidden_annex"
            else:
                topology["unresolved_native_elements"][0]["position"][2] = 2
            with self.subTest(change=change):
                self.assertFalse(
                    dungeon_native_flow._portal_approach_gates(topology)[
                        "physical_doors"
                    ]
                )
