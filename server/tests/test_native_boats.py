import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from test_native_boat_catalog import seeded_indexes

from wakfu_server import native_boats


class NativeBoatTests(unittest.TestCase):
    def test_boarding_accepts_the_unique_original_floor_below_a_dock(self):
        dock = dict(map_id=1305, x=19, y=-21, source_position=dict(x=19, y=-20, z=-18))
        actor = dict(map_id=1305, instance_id=0, x=19, y=-21, z=-20)
        with patch(
            "wakfu_server.combat_geometry.published_geometry",
            return_value=SimpleNamespace(
                cells={(19, -21, -20), (18, -21, -20)},
                outgoing={(19, -21, -20): [(18, -21, -20)]},
                incoming={},
            ),
        ) as geometry:
            native_boats._boarding_position(actor, dock)
            for invalid in (
                dict(actor, x=18),
                dict(actor, map_id=1309),
                dict(actor, instance_id=9),
                dict(actor, z=-24),
            ):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    native_boats._boarding_position(invalid, dock)
            geometry.return_value.cells.add((19, -21, -22))
            with self.assertRaises(ValueError):
                native_boats._boarding_position(actor, dock)
            geometry.return_value.cells.remove((19, -21, -22))
            geometry.return_value.outgoing.clear()
            with self.assertRaises(ValueError):
                native_boats._boarding_position(actor, dock)

    def setUp(self):
        catalog = patch.object(native_boats, "_indexes", return_value=seeded_indexes())
        catalog.start()
        self.addCleanup(catalog.stop)
        self.character = dict(
            id=7, account_id=9, map_id=504, instance_id=0, x=4, y=3, z=9, level=50
        )
        self.body = struct.pack(">qq", 18259, 21678)
        self.geometry = lambda map_id: {"edges": [((-3, -4, 6), (-3, -3, 6))]}

    def resolve(self, body=None, character=None, **kwargs):
        return native_boats.resolve(
            character or self.character,
            body or self.body,
            source_allowed=kwargs.get("source_allowed", lambda c, s: True),
            geometry=kwargs.get("geometry", self.geometry),
        )

    def test_original_link_resolves_original_xy_and_unique_native_height(self):
        route = self.resolve()
        self.assertEqual(route["native_link_id"], 550)
        self.assertEqual(
            route["destination"], dict(map_id=794, instance_id=0, x=-3, y=-4, z=6)
        )
        self.assertEqual(route["animation"]["duration_ms"], 4800)

    def test_original_link_is_bidirectional(self):
        route = self.resolve(
            struct.pack(">qq", 21678, 18259),
            dict(self.character, map_id=794),
            geometry=lambda m: {"edges": [((4, 2, 9), (4, 3, 9))]},
        )
        self.assertEqual(route["destination"]["map_id"], 504)
        self.assertEqual(route["native_link_id"], 550)

    def test_no_all_to_all_or_self_travel(self):
        for target in (18259, 999999):
            with self.assertRaises(ValueError):
                self.resolve(struct.pack(">qq", 18259, target))

    def test_private_scene_foreign_source_and_malformed_requests_rejected(self):
        for character, body in (
            (dict(self.character, instance_id=2), self.body),
            (dict(self.character, map_id=527), self.body),
            (self.character, b"x"),
        ):
            with self.assertRaises(ValueError):
                self.resolve(body, character)

    def test_source_authority_is_mandatory_and_receives_original_position(self):
        received = []

        def deny(character, source):
            received.append(source)
            return False

        with self.assertRaises(ValueError):
            self.resolve(source_allowed=deny)
        self.assertEqual(received[0]["source_position"], dict(x=4, y=3, z=9))

    def test_missing_or_ambiguous_native_altitudes_rejected(self):
        for edges in ([], [((-3, -4, 6), (-3, -4, 7))]):
            with self.assertRaises(ValueError):
                self.resolve(geometry=lambda m: {"edges": edges})

    def test_catalog_boat_only_consults_arrival_authority_for_empty_edge_column(self):
        def resolve():
            return native_boats.resolve(
                self.character, self.body, source_allowed=lambda actor, dock: True
            )

        expected = self.resolve()
        with patch("wakfu_server.spatial_geometry.catalog_edges") as edges, patch(
            "wakfu_server.combat_terrain.map_geometry"
        ) as geometry, patch("wakfu_server.native_boat_arrivals.arrival") as arrival:
            column = edges.return_value.native_index.call
            column.return_value = [[-3, -4, 6]]
            self.assertEqual(resolve(), expected)
            edges.assert_called_once_with(794)
            column.assert_called_once_with("geometry.edge_column", x=-3, y=-4)
            column.return_value = [[-3, -4, 6], [-3, -4, 7]]
            with self.assertRaisesRegex(ValueError, "not uniquely walkable"):
                resolve()
            geometry.assert_not_called()
            arrival.assert_not_called()
            column.return_value = []
            arrival.return_value = (-3, -4, 6)
            self.assertEqual(resolve(), expected)
            geometry.assert_called_once_with(794)
            arrival.assert_called_once_with(
                native_boats._indexes()[0][21678], geometry.return_value
            )

    def test_only_missing_column_operation_falls_back_to_original_edges(self):
        from wakfu_server.spatial_native import NativeSpatialError

        def resolve():
            return native_boats.resolve(
                self.character, self.body, source_allowed=lambda actor, dock: True
            )

        with patch("wakfu_server.spatial_geometry.catalog_edges") as edges, patch(
            "wakfu_server.combat_terrain.map_geometry", side_effect=self.geometry
        ) as geometry:
            column = edges.return_value.native_index.call
            column.side_effect = NativeSpatialError(
                "invalid", "Unknown native geometry operation: geometry.edge_column"
            )
            self.assertEqual(resolve(), self.resolve())
            column.side_effect = NativeSpatialError("invalid", "Invalid geometry")
            with self.assertRaisesRegex(NativeSpatialError, "Invalid geometry"):
                resolve()
            geometry.assert_called_once_with(794)

    def test_unknown_criteria_do_not_become_unconditional(self):
        for expression in (
            "False",
            "IsAchievementComplete(2192)",
            "IsBefore(03,03,2023,16,00,00)",
            "True",
            "",
        ):
            self.assertEqual(
                native_boats.criterion_allowed(expression, self.character),
                expression == "",
            )
        self.assertTrue(
            native_boats.criterion_allowed("GetRealLevel() >= 40", self.character)
        )
        self.assertFalse(
            native_boats.criterion_allowed("GetRealLevel() >= 51", self.character)
        )
        self.assertFalse(
            native_boats.criterion_allowed("GetRealLevel() >= 1", {"level": True})
        )

    def test_catalog_contains_all_original_boats_and_links(self):
        self.assertEqual(len(native_boats._indexes()[0]), 87)
        self.assertEqual(sum(map(len, native_boats._indexes()[1].values())), 393)
        self.assertEqual(native_boats._indexes()[0][18259]["label_id"], 97)
        self.assertEqual(native_boats._indexes()[0][18259]["map_id"], 504)

    def test_returned_source_copy_cannot_modify_catalog(self):
        row = native_boats.source(self.character, self.body)
        row["source_position"]["z"] = 9999
        self.assertEqual(
            native_boats.source(self.character, self.body)["source_position"]["z"], 9
        )
