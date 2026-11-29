"""Reviewed exterior aliases share the pinned native exit gate."""

from copy import deepcopy
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import MagicMock, patch

from wakfu_server import (
    dungeon_exit,
    dungeon_object_states,
    dungeon_runtime,
    generic_transports,
)


KALI_V4 = (
    Path(__file__).with_name("fixtures")
    / "native_active_boss_phases"
    / "native_dungeon_121.json"
)


def native_exit(source_id, x, y, z):
    """Installed definition 2381 exposes an exact free destination at each object."""
    return dict(
        map_id=1129,
        id=source_id,
        x=x,
        y=y,
        z=z,
        approach_positions=[],
        approach_blocks_center=False,
        destinations=[
            dict(
                destination_id=2628,
                map_id=1122,
                x=0,
                y=-70,
                z=0,
                direction=3,
                criterion="",
                cyZ=-1,
                cyX=0,
                cyW=0,
                item_reference=0,
                native_altitude_walkable=True,
            ),
        ],
    )


class DungeonExitAliasTests(unittest.TestCase):
    def setUp(self):
        self.configuration = json.loads(KALI_V4.read_text())
        self.assertEqual(self.configuration["version"], 4)
        self.topology = self.configuration["topology"]
        self.canonical = native_exit(27522, -33, -43, -4)
        self.alias = native_exit(27523, -25, -84, -2)
        self.sources = {row["id"]: row for row in (self.canonical, self.alias)}
        self.character = dict(id=7, map_id=1129, instance_id=123, x=-25, y=-84, z=-2)
        self.run = dict(
            context_route_key="native_dungeon_121",
            context_policy_version=4,
            instance_id=123,
            entry_map_id=1122,
        )

    def lookup(self, map_id, identity):
        return self.sources.get(identity) if map_id == 1129 else None

    def request(self, identity, target=2628):
        return struct.pack(">qiBi", identity, target, 0, 2)

    def allowed_approach(self, character, source):
        return all(character[key] == source[key] for key in ("x", "y", "z"))

    def leave(self, identity, *, status, target=2628):
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [
            {"present": 1},
            {"status": status},
        ]
        with (
            patch.object(generic_transports, "source", side_effect=self.lookup),
            patch.object(
                dungeon_runtime,
                "configuration_for_instance",
                return_value=(self.run, self.configuration),
            ),
            patch.object(
                dungeon_exit,
                "_leave",
                side_effect=lambda *_args, destination_for, **_kwargs: destination_for(
                    db, self.character, self.run
                ),
            ),
        ):
            return dungeon_exit.leave(
                object(),
                2,
                "lease",
                7,
                self.request(identity, target),
                source_allowed=self.allowed_approach,
                in_fight=lambda _: False,
            )

    def projection(self, *, completed, unlocked_room):
        return dungeon_object_states.packets(
            self.topology,
            list(self.sources.values()),
            map_id=1129,
            instance_id=123,
            unlocked_room=unlocked_room,
            completed=completed,
        )

    def state_packet(self, source, *, enabled):
        return dungeon_object_states.state_packet(
            source, map_id=1129, instance_id=123, visible=enabled, usable=enabled
        )

    def test_v4_manual_alias_and_canonical_return_share_gate_and_destination(self):
        for source, status in (
            (self.alias, "active"),
            (self.alias, "completed"),
            (self.canonical, "active"),
            (self.canonical, "completed"),
        ):
            with self.subTest(source=source["id"], status=status):
                for axis in ("x", "y", "z"):
                    self.character[axis] = int(source[axis])
                self.assertEqual(
                    self.leave(source["id"], status=status),
                    source["destinations"][0],
                )
        self.assertEqual(
            self.projection(completed=False, unlocked_room=1),
            tuple(
                self.state_packet(source, enabled=True)
                for source in self.sources.values()
            ),
        )
        with patch.object(generic_transports, "source", side_effect=self.lookup):
            self.assertEqual(
                dungeon_exit.automatic_destination(
                    self.character, self.run, self.configuration
                ),
                {"map_id": 1122, "x": 0, "y": -70, "z": 0},
            )

    def test_v4_rejects_wrong_endpoint_approach_and_changed_native_criteria(self):
        self.alias["destinations"].append(
            dict(self.alias["destinations"][0], destination_id=2629)
        )
        with self.assertRaisesRegex(ValueError, "exit is locked"):
            self.leave(27523, status="completed", target=2629)
        self.character["x"] += 2
        with self.assertRaisesRegex(ValueError, "source is not authorized"):
            self.leave(27523, status="completed")
        self.canonical["destinations"][0]["criterion"] = "GetRealLevel() >= 1000"
        with self.assertRaisesRegex(ValueError, "exit is locked"):
            self.leave(27523, status="completed")
        self.assertIn(
            self.state_packet(self.alias, enabled=False),
            self.projection(completed=True, unlocked_room=1),
        )

    def test_final_room_alias_inherits_completed_gate(self):
        final_room = deepcopy(self.topology["rooms"][0])
        final_room.update(order=2, cells=[[-33, -43, -4], [-25, -84, -2]])
        self.topology["rooms"][0]["cells"] = [
            cell
            for cell in self.topology["rooms"][0]["cells"]
            if cell not in final_room["cells"]
        ]
        self.topology["rooms"].append(final_room)
        for key in ("physical_exit_objects", "equivalent_native_exit_aliases"):
            for binding in self.topology[key]:
                binding["room_order"] = 2
        with self.assertRaisesRegex(ValueError, "exit is locked"):
            self.leave(27523, status="active")
        self.assertIn(
            self.state_packet(self.alias, enabled=False),
            self.projection(completed=False, unlocked_room=2),
        )
        self.assertEqual(
            self.leave(27523, status="completed"), self.alias["destinations"][0]
        )
        self.assertIn(
            self.state_packet(self.alias, enabled=True),
            self.projection(completed=True, unlocked_room=2),
        )
