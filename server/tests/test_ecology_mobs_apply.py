"""Fresh world-side guards for externally prepared monster movement."""

import unittest
import struct
from unittest.mock import patch

from wakfu_server import ecology_mobs, monster_wander
from wakfu_server.world import World


def prepared_movement_packet(actor_id, origin, destination):
    """Encode one explicit fixture edge; this helper does no path planning."""
    from protocol_codec import DIRECTIONS

    dx, dy = destination[0] - origin[0], destination[1] - origin[1]
    direction = next(
        index for index, (_, x, y) in DIRECTIONS.items() if (x, y) == (dx, dy)
    )
    dz = destination[2] - origin[2]
    if not -16 <= dz <= 15:
        raise ValueError("Fixture height delta exceeds native movement range")
    return 13852, struct.pack(
        ">qiihBB", actor_id, *origin, 1, direction << 5 | (dz & 31)
    )


class LockProbe:
    def __init__(self):
        self.entered = 0

    def __enter__(self):
        self.entered += 1
        return self

    def __exit__(self, *_args):
        return False


class FakeGroups:
    def __init__(self, rows=(), move_result=True, move_results=None):
        self.lock = LockProbe()
        self.rows = list(rows)
        self.move_result = move_result
        self.move_results = list(move_results or ())
        self.move_calls = []

    def wander_snapshot(self, *_scope):
        return self.rows

    def move_members(self, key, expected, replacement):
        self.move_calls.append((key, expected, replacement))
        if self.move_results:
            return self.move_results.pop(0)
        return self.move_result


class FakeHarvests:
    def __init__(self, targets=()):
        self.lock = LockProbe()
        self.targets = set(targets)


class FakeWorld(World):
    def __init__(self, players):
        self.emitted = []
        super().__init__(lambda *_: (0, b""), lambda *_: (0, b""), lambda *_: None)
        for player in players:
            self.join(
                "fixture-" + str(player["id"]),
                object(),
                dict(
                    player,
                    account_id=player.get("account_id", player["id"]),
                    instance_id=player.get("instance_id", 0),
                    direction=0,
                ),
            )

    def emit_location(self, *event):
        self.emitted.append(event)

    def emit_location_batch(self, map_id, instance_id, packets):
        self.emitted.append((map_id, instance_id, tuple(packets)))


class EcologyMobsApplyTests(unittest.TestCase):
    scope = (1134, 0)
    configuration = {
        "move_probability": 1.0,
        "radius": 3,
        "min_steps": 1,
        "max_steps": 1,
    }

    def movement(self, actor_id=-7001, origin=(0, 0, 0), destination=(1, 0, 0)):
        opcode, payload = prepared_movement_packet(actor_id, origin, destination)
        return [[opcode, payload.hex()]]

    def proposal(self, *, packets=None):
        before = {"id": -7001, "ref": 60, "team": 1, "x": 0, "y": 0, "z": 0}
        after = dict(before, x=1)
        return {
            "kind": "wander",
            "world_epoch": "boot-a",
            "scope": list(self.scope),
            "group_id": 17,
            "expected_members": [before],
            "moved_members": [after],
            "packets": self.movement() if packets is None else packets,
            "configuration": self.configuration,
        }

    def apply(self, proposal, *, groups=None, harvests=None, players=None):
        groups = groups or FakeGroups(
            [
                {
                    "group_id": 17,
                    "status": "available",
                    "members": proposal["expected_members"],
                }
            ]
        )
        harvests = harvests or FakeHarvests()
        world = FakeWorld(
            players
            if players is not None
            else [
                {
                    "id": 9001,
                    "map_id": self.scope[0],
                    "instance_id": self.scope[1],
                    "x": 20,
                    "y": 20,
                    "z": 0,
                }
            ]
        )
        with patch.object(
            monster_wander, "policy", return_value=self.configuration
        ), patch.object(ecology_mobs.time, "monotonic", return_value=0.0), patch(
            "wakfu_server.ecology_mobs.habitat_destination_allowed",
            return_value=True,
        ), patch(
            "wakfu_server.ecology_mobs._native_habitat_paths_allowed", return_value=True
        ):
            result = ecology_mobs.apply(
                object(), groups, harvests, world, proposal, world_epoch="boot-a"
            )
        return result, groups, harvests, world

    def test_stale_world_epoch_is_rejected_before_live_locks(self):
        proposal = self.proposal()
        groups = FakeGroups()
        harvests = FakeHarvests()
        world = FakeWorld([])
        result = ecology_mobs.apply(
            object(), groups, harvests, world, proposal, world_epoch="boot-b"
        )
        self.assertEqual(result, {"status": "stale_epoch"})
        self.assertEqual(groups.lock.entered, 0)
        self.assertEqual(harvests.lock.entered, 0)

    def test_fixed_rig_wander_keeps_facing_and_regular_group_path(self):
        # Native csR from the Queen's six-edge walk at 07:49:06 UTC.
        queen = dict(id=-1125900197150592, ref=4251, team=1, x=-23, y=5, z=0)
        path = "fffbffffeeb24080ffffffe900000005000006a0a0e020e0a0"
        ordinary = self.proposal()
        walk = ordinary["packets"][0]
        move = dict(
            group_id=17,
            expected_members=[queen, *ordinary["expected_members"]],
            moved_members=[dict(queen, x=-25, y=3), *ordinary["moved_members"]],
            packets=[[13852, path], walk],
        )
        expected = (
            (13259, struct.pack(">qiihBB", queen["id"], -25, 3, 0, 0, 0)),
            (13852, bytes.fromhex(walk[1])),
        )
        for bulk in (False, True):
            proposal = dict(
                kind="wander_bulk" if bulk else "wander",
                world_epoch="boot-a",
                scope=list(self.scope),
                configuration=self.configuration,
                **({"moves": [move]} if bulk else move),
            )
            for accepted in (True, False):
                groups = FakeGroups(
                    [
                        dict(
                            group_id=17,
                            status="available",
                            members=move["expected_members"],
                        )
                    ],
                    move_result=accepted,
                )
                result, _, _, world = self.apply(proposal, groups=groups)
                self.assertEqual(
                    result["status"], "applied" if accepted else "stale_group"
                )
                self.assertEqual(groups.move_calls[0][2], move["moved_members"])
                if not accepted:
                    self.assertEqual(world.emitted, [])
                elif bulk:
                    self.assertEqual(world.emitted, [(*self.scope, expected)])
                else:
                    self.assertEqual(
                        world.emitted, [(*self.scope, *p) for p in expected]
                    )
        self.assertEqual(move["packets"][0], [13852, path])

    def test_locked_world_group_spawn_preserves_valid_facing_and_identity(self):
        from wakfu_server.combat_monster_world import spawn_group
        from wakfu_server.monsters import owned_instance

        actor = owned_instance(4251, 98, -7021, map_id=527, x=-23, y=5, z=0)

        def appearance(direction):
            return spawn_group([actor], group_id=17, direction=direction)

        front = appearance(3)
        self.assertEqual(struct.unpack_from(">q", front, 3)[0], actor["id"])
        self.assertNotEqual(appearance(1), front)
        for direction in (0, 2, 4, 5, 6, 7):
            self.assertEqual(appearance(direction), front)
        with self.assertRaises(ValueError):
            appearance(8)

    def test_current_harvest_claim_blocks_stale_movement_plan(self):
        proposal = self.proposal()
        groups = FakeGroups(
            [
                {
                    "group_id": 17,
                    "status": "available",
                    "members": proposal["expected_members"],
                }
            ]
        )
        harvests = FakeHarvests({-7001})
        world = FakeWorld(
            [
                {
                    "id": 9001,
                    "map_id": self.scope[0],
                    "instance_id": 0,
                    "x": 20,
                    "y": 20,
                    "z": 0,
                }
            ]
        )
        with patch.object(monster_wander, "policy", return_value=self.configuration):
            result = ecology_mobs.apply(
                object(), groups, harvests, world, proposal, world_epoch="boot-a"
            )
        self.assertEqual(result, {"status": "harvesting"})
        self.assertEqual(groups.move_calls, [])
        self.assertEqual(world.emitted, [])

    def test_intermediate_path_collision_with_player_or_other_group_rejects_move(self):
        proposal = self.proposal()
        own = proposal["expected_members"][0]
        other_group = {
            "group_id": 18,
            "status": "available",
            "members": [{"id": -7002, "ref": 60, "team": 1, "x": 1, "y": 0, "z": 0}],
        }
        cases = (
            (
                [
                    {
                        "id": 9001,
                        "map_id": 1134,
                        "instance_id": 0,
                        "x": 1,
                        "y": 0,
                        "z": 0,
                    }
                ],
                [],
            ),
            (
                [
                    {
                        "id": 9001,
                        "map_id": 1134,
                        "instance_id": 0,
                        "x": 20,
                        "y": 20,
                        "z": 0,
                    }
                ],
                [other_group],
            ),
        )
        for players, other_groups in cases:
            with self.subTest(
                players=players[0]["id"], other_groups=bool(other_groups)
            ):
                groups = FakeGroups(
                    [
                        {"group_id": 17, "status": "available", "members": [own]},
                        *other_groups,
                    ]
                )
                result, _, _, world = self.apply(
                    proposal, groups=groups, players=players
                )
                self.assertEqual(result, {"status": "occupied"})
                self.assertEqual(groups.move_calls, [])
                self.assertEqual(world.emitted, [])

    def test_stale_group_cas_and_malformed_path_never_publish(self):
        proposal = self.proposal()
        groups = FakeGroups(
            [
                {
                    "group_id": 17,
                    "status": "available",
                    "members": proposal["expected_members"],
                }
            ],
            move_result=False,
        )
        result, _, _, world = self.apply(proposal, groups=groups)
        self.assertEqual(result, {"status": "stale_group"})
        self.assertEqual(world.emitted, [])

        malformed_packets = (
            [[13852, "00"]],
            [[13852, struct.pack(">qiihB", -7001, 0, 0, 0, 1).hex()]],
        )
        for packets in malformed_packets:
            malformed = self.proposal(packets=packets)
            groups = FakeGroups(
                [
                    {
                        "group_id": 17,
                        "status": "available",
                        "members": malformed["expected_members"],
                    }
                ]
            )
            with self.subTest(payload=packets[0][1]), self.assertRaises(
                (ValueError, struct.error)
            ):
                self.apply(malformed, groups=groups)
            self.assertEqual(groups.move_calls, [])

    def test_bulk_wander_keeps_per_group_cas_and_publishes_successes_in_one_batch(self):
        first = {"id": -7001, "ref": 60, "team": 1, "x": 0, "y": 0, "z": 0}
        first_after = dict(first, x=1)
        second = {"id": -7002, "ref": 60, "team": 1, "x": 3, "y": 0, "z": 0}
        second_after = dict(second, x=4)
        first_packet = self.movement(-7001, (0, 0, 0), (1, 0, 0))
        second_packet = self.movement(-7002, (3, 0, 0), (4, 0, 0))
        proposal = {
            "kind": "wander_bulk",
            "world_epoch": "boot-a",
            "scope": list(self.scope),
            "configuration": self.configuration,
            "moves": [
                dict(
                    group_id=17,
                    expected_members=[first],
                    moved_members=[first_after],
                    packets=first_packet,
                ),
                dict(
                    group_id=18,
                    expected_members=[second],
                    moved_members=[second_after],
                    packets=second_packet,
                ),
            ],
        }
        groups = FakeGroups(
            [
                {"group_id": 17, "status": "available", "members": [first]},
                {"group_id": 18, "status": "available", "members": [second]},
            ],
            move_results=[False, True],
        )
        result, _, _, world = self.apply(proposal, groups=groups)
        self.assertEqual(
            result,
            {
                "status": "applied",
                "applied_groups": 1,
                "skipped_groups": 1,
                "skip_reason": "cas_or_guard",
            },
        )
        self.assertEqual(len(groups.move_calls), 2)
        self.assertEqual(len(world.emitted), 1)
        map_id, instance_id, emitted = world.emitted[0]
        self.assertEqual((map_id, instance_id), self.scope)
        self.assertEqual(emitted, ((13852, bytes.fromhex(second_packet[0][1])),))

    def test_bulk_wander_skips_invalid_actor_packet_without_blocking_valid_group(self):
        first = {"id": -7001, "ref": 60, "team": 1, "x": 0, "y": 0, "z": 0}
        first_after = dict(first, x=1)
        second = {"id": -7002, "ref": 60, "team": 1, "x": 3, "y": 0, "z": 0}
        second_after = dict(second, x=4)
        valid_packet = self.movement(-7002, (3, 0, 0), (4, 0, 0))
        proposal = {
            "kind": "wander_bulk",
            "world_epoch": "boot-a",
            "scope": list(self.scope),
            "configuration": self.configuration,
            "moves": [
                dict(
                    group_id=17,
                    expected_members=[first],
                    moved_members=[first_after],
                    packets=self.movement(-7999, (0, 0, 0), (1, 0, 0)),
                ),
                dict(
                    group_id=18,
                    expected_members=[second],
                    moved_members=[second_after],
                    packets=valid_packet,
                ),
            ],
        }
        groups = FakeGroups(
            [
                {"group_id": 17, "status": "available", "members": [first]},
                {"group_id": 18, "status": "available", "members": [second]},
            ]
        )
        result, _, _, world = self.apply(proposal, groups=groups)
        self.assertEqual(result["status"], "applied", result)
        self.assertEqual(result.get("applied_groups"), 1, result)
        self.assertEqual(result["skipped_groups"], 1)
        self.assertEqual([call[0] for call in groups.move_calls], [(1134, 0, 18)])
        self.assertEqual(len(world.emitted), 1)

    def test_bulk_wander_rechecks_habitat_per_group_without_blocking_valid_group(self):
        first = {"id": -7001, "ref": 60, "team": 1, "x": 0, "y": 0, "z": 0}
        first_after = dict(first, x=1)
        second = {"id": -7002, "ref": 60, "team": 1, "x": 3, "y": 0, "z": 0}
        second_after = dict(second, x=4)
        first_packet = self.movement(-7001, (0, 0, 0), (1, 0, 0))
        second_packet = self.movement(-7002, (3, 0, 0), (4, 0, 0))
        proposal = {
            "kind": "wander_bulk",
            "world_epoch": "boot-a",
            "scope": list(self.scope),
            "configuration": self.configuration,
            "moves": [
                dict(
                    group_id=17,
                    expected_members=[first],
                    moved_members=[first_after],
                    packets=first_packet,
                ),
                dict(
                    group_id=18,
                    expected_members=[second],
                    moved_members=[second_after],
                    packets=second_packet,
                ),
            ],
        }
        groups = FakeGroups(
            [
                {"group_id": 17, "status": "available", "members": [first]},
                {"group_id": 18, "status": "available", "members": [second]},
            ]
        )
        allowed = lambda _map, _instance, cell, **_kwargs: cell[0] != 1
        with patch.object(
            monster_wander, "policy", return_value=self.configuration
        ), patch.object(ecology_mobs.time, "monotonic", return_value=0.0), patch(
            "wakfu_server.ecology_mobs._native_habitat_paths_allowed",
            side_effect=lambda scope, paths: all(
                allowed(*scope, cell) for path in paths.values() for cell in path
            ),
        ):
            result = ecology_mobs.apply(
                object(),
                groups,
                FakeHarvests(),
                FakeWorld(
                    [
                        {
                            "id": 9001,
                            "map_id": self.scope[0],
                            "instance_id": 0,
                            "x": 20,
                            "y": 20,
                            "z": 0,
                        }
                    ]
                ),
                proposal,
                world_epoch="boot-a",
            )
        self.assertEqual(result["status"], "applied", result)
        self.assertEqual(result["applied_groups"], 1)
        self.assertEqual(result["skipped_groups"], 1)
        self.assertEqual([call[0] for call in groups.move_calls], [(1134, 0, 18)])


if __name__ == "__main__":
    unittest.main()
