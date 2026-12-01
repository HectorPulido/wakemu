from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from struct import pack
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import wakfu_server
from wakfu_server import misty_sanctuary_barriers as barriers
from wakfu_server import environment_doors
from wakfu_server.dungeon_object_states import physical_door_payload


def movement(cells):
    return {
        "start_position": dict(zip("xyz", cells[0])),
        "steps": [
            {f"d{axis}": b - a for axis, a, b in zip("xyz", start, end)}
            for start, end in zip(cells, cells[1:])
        ],
    }


class MistySanctuaryBarrierTest(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 29, tzinfo=timezone.utc)
        self.outside = (208, -174, 0)
        self.door = (208, -175, 0)
        self.inside = (208, -176, 0)
        self.controller = SimpleNamespace(enabled=Mock(return_value=True))
        self.enterContext(
            patch.object(
                wakfu_server, "misty_sanctuary_controller", self.controller, create=True
            )
        )
        self.enterContext(
            patch.object(
                barriers,
                "_interior",
                side_effect=lambda ident: {self.inside}
                if ident == 35125
                else frozenset(),
            )
        )
        self.db = Mock()
        self.store = Mock()
        self.store.connection.side_effect = lambda: nullcontext(self.db)
        self.store.now.return_value = self.now
        self.row = {"object_id": 35125, "opened_at": None}
        self.db.execute.return_value.fetchall.return_value = [self.row]

    def character(self, point, map_id=1409):
        return dict(map_id=map_id, instance_id=0, **dict(zip("xyz", point)))

    def test_only_the_current_opening_releases_its_own_barriers(self):
        request = movement([self.outside, self.door, self.inside])
        player = self.character(self.outside)
        self.assertIn(self.door, barriers.closed_cells(self.store, player, request))
        self.row["opened_at"] = self.now - timedelta(hours=1) + timedelta(seconds=1)
        blocked = barriers.closed_cells(self.store, player, request)
        self.assertNotIn(self.door, blocked)
        self.assertIn((5, 12, 53), blocked)
        self.row["opened_at"] = self.now - timedelta(hours=1)
        self.assertIn(self.door, barriers.closed_cells(self.store, player, request))

    def test_closed_gate_permits_egress_but_rejects_reentry_in_same_walk(self):
        player = self.character(self.inside)
        escaping = movement([self.inside, self.door, self.outside])
        self.assertNotIn(self.door, barriers.closed_cells(self.store, player, escaping))
        reentry = movement(
            [self.inside, self.door, self.outside, self.door, self.inside]
        )
        with self.assertRaisesRegex(ValueError, "sanctuary is closed"):
            barriers.closed_cells(self.store, player, reentry)
        with self.assertRaises(ValueError):
            barriers.closed_cells(
                self.store,
                self.character(self.door),
                movement([self.door, self.inside]),
            )

    def test_world_movement_replaces_only_managed_door_collisions(self):
        ordinary = (199, -155, 0)
        other_sanctuary = (5, 12, 53)
        player = self.character(self.outside)
        request = movement([self.outside, self.door, self.inside])
        spatial = Mock()
        spatial.call.side_effect = lambda _, request, blocked: blocked
        with (
            patch.object(environment_doors, "_passage", return_value=None),
            patch.object(
                environment_doors,
                "blocked_cells",
                return_value=frozenset((self.door, ordinary, other_sanctuary)),
            ),
            patch("wakfu_server.spatial_native.get_spatial", return_value=spatial),
        ):
            self.row["opened_at"] = self.now
            blocked = environment_doors.validate_movement(self.store, player, request)
            self.assertNotIn(self.door, blocked)
            self.assertIn(ordinary, blocked)
            self.assertIn(other_sanctuary, blocked)
            self.controller.enabled.return_value = False
            blocked = environment_doors.validate_movement(self.store, player, request)
            self.assertIn(self.door, blocked)

    def test_hydration_and_refresh_draw_same_gate_and_retreat_is_per_owner(self):
        def packet(opened):
            payload = physical_door_payload(opened=opened)
            return (12344, pack(">qH", 35111, len(payload)) + payload)

        for point, opened in ((self.inside, True), (self.outside, False)):
            player = self.character(point)
            with self.subTest(point=point):
                self.assertEqual(
                    tuple(barriers.snapshots(self.store, player, {35111})),
                    (packet(opened),),
                )
                rows = [{"id": 35111, "payload_hex": "00"}]
                barriers.project(self.store, player, rows)
                self.assertEqual(
                    rows[0]["payload_hex"], physical_door_payload(opened=opened).hex()
                )

        self.controller.enabled.return_value = False
        self.assertEqual(
            tuple(barriers.snapshots(self.store, self.character(self.inside), {35111})),
            (),
        )
        self.controller.enabled.reset_mock()
        self.assertEqual(
            tuple(
                barriers.snapshots(
                    self.store, self.character(self.inside, 1401), {35111}
                )
            ),
            (),
        )
        self.controller.enabled.assert_not_called()
