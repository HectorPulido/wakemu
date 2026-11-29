import struct
import unittest
from copy import deepcopy
from unittest.mock import patch

from wakfu_server import dungeon_instances, dungeon_transport, generic_transports


class DungeonTransportResolutionTests(unittest.TestCase):
    def test_resolves_only_exact_configured_normal_dungeon_choice(self):
        body = struct.pack(">qiBi", 26842, 2504, 0, 2)
        resolved = dungeon_transport.resolve_request(527, body)
        self.assertEqual(resolved["route"].key, "jalato_normal")
        self.assertEqual(resolved["route"].template_id, 91)
        self.assertEqual(resolved["route"].definition_id, 90)
        self.assertEqual(
            resolved["destination"],
            {"map_id": 1086, "x": 4, "y": -12, "z": 0, "direction": 7},
        )
        self.assertNotIn("instance_id", resolved["destination"])

    def test_native_stasis_and_auto_downscale_are_preserved_for_configured_dungeon(
        self,
    ):
        selected = dungeon_transport.resolve_request(
            527, struct.pack(">qiBi", 26842, 2504, 1, 5)
        )
        self.assertEqual(
            selected["difficulty_selection"], dict(stasis_level=5, competitive=True)
        )
        selected = dungeon_transport.resolve_request(
            527, struct.pack(">qiBi", 26842, 2504, 0, 1)
        )
        self.assertEqual(
            selected["difficulty_selection"], dict(stasis_level=1, competitive=False)
        )

    def test_neo_alternative_and_nonconfigured_choice_are_not_intercepted(self):
        neo_body = struct.pack(">qiBi", 26842, 4759, 0, 2)
        other_teleporter = struct.pack(">qiBi", 26842, 2504, 0, 2)
        self.assertIsNone(dungeon_transport.resolve_request(527, neo_body))
        self.assertIsNone(dungeon_transport.resolve_request(1134, other_teleporter))

    def test_transport_service_does_not_claim_unconfigured_generic_destinations(self):
        body = struct.pack(">qiBi", 26842, 4759, 0, 2)
        self.assertIsNone(
            dungeon_transport.enter(
                None,
                1,
                "generation",
                1,
                527,
                body,
                criterion_allowed=None,
                source_allowed=None,
            )
        )

    def test_malformed_or_unsupported_mode_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "request length"):
            dungeon_transport.resolve_request(527, b"short")
        with self.assertRaisesRegex(ValueError, "teleporter mode"):
            dungeon_transport.resolve_request(
                527, struct.pack(">qiBi", 26842, 2504, 2, 2)
            )
        with self.assertRaisesRegex(ValueError, "teleporter mode"):
            dungeon_transport.resolve_request(
                527, struct.pack(">qiBi", 26842, 2504, 0, 11)
            )


class DungeonSameContextEntranceTests(unittest.TestCase):
    def setUp(self):
        self.canonical = dungeon_instances.EntryRoute(
            "native_dungeon_149", 152, 149, 235, 17373, 1000, 456, ""
        )
        self.routes = {self.canonical.key: self.canonical}
        self.config = {
            "route": vars(self.canonical),
            "topology": {
                "asset_map_id": 456,
                "native_same_context_entries": [
                    {"map_id": 1211, "source_id": 17364, "destination_id": 1000}
                ],
            },
        }
        self.sources = [
            generic_transports.source(235, 17373),
            generic_transports.source(1211, 17364),
        ]

    def prepare(self, sources=None):
        return dungeon_instances._derive_entry_aliases(
            self.routes, [self.config], native_rows=sources or self.sources
        )

    def test_same_destination_alias_resolves_with_its_own_native_approach(self):
        with patch.object(dungeon_instances, "_ROUTES", self.prepare()):
            original = dungeon_transport.resolve_route(235, 17373, 1000, flag=1, mode=5)
            mine = dungeon_transport.resolve_route(1211, 17364, 1000, flag=1, mode=5)
            self.assertIs(original["route"], self.canonical)
            self.assertEqual(
                dungeon_instances.canonical_context_key(mine["route"]),
                self.canonical.key,
            )
            self.assertEqual(mine["destination"], original["destination"])
            self.assertEqual(
                mine["difficulty_selection"], original["difficulty_selection"]
            )
            self.assertIn(
                dict(x=8368, y=8352, z=0), mine["source"]["approach_positions"]
            )
            self.assertIsNone(dungeon_transport.resolve_route(1211, 17364, 1001))

    def test_alias_cannot_change_the_native_definition_destination_or_cost(self):
        for field, altered in (("criterion", "False"), ("x", 1), ("cyW", 1)):
            with self.subTest(field=field):
                sources = deepcopy(self.sources)
                sources[1]["destinations"][0][field] = altered
                with self.assertRaisesRegex(RuntimeError, "changes its destination"):
                    self.prepare(sources)
        sources = deepcopy(self.sources)
        sources[1]["definition_id"] += 1
        with self.assertRaisesRegex(RuntimeError, "changes its destination"):
            self.prepare(sources)


if __name__ == "__main__":
    unittest.main()


class DungeonLegacyTransportGuardTests(unittest.TestCase):
    def setUp(self):
        from wakfu_server.dungeon_instances import EntryRoute

        self.route = EntryRoute(
            key="legacy",
            template_id=1000312,
            definition_id=1000312,
            entry_map_id=527,
            entry_object_id=1,
            destination_id=10,
            start_map_id=312,
            criterion="",
            native_template_id=-1,
        )
        self.destination = dict(
            destination_id=10,
            map_id=312,
            criterion="",
            cyZ=-1,
            x=1,
            y=2,
            z=3,
            direction=0,
            native_altitude_walkable=True,
            item_reference=0,
            cyW=0,
            cyX=0,
        )

    def resolve(self):
        from unittest.mock import patch

        with patch.object(
            dungeon_transport.dungeon_instances,
            "route_for_entry",
            return_value=self.route,
        ), patch.object(
            dungeon_transport.generic_transports,
            "source",
            return_value={"destinations": [self.destination]},
        ):
            return dungeon_transport.resolve_request(
                527, struct.pack(">qiBi", 1, 10, 0, 2)
            )

    def test_native_template_is_separate_from_local_run_template(self):
        self.assertEqual(self.resolve()["route"].template_id, 1000312)
        self.destination["cyZ"] = 0
        with self.assertRaisesRegex(ValueError, "no longer matches"):
            self.resolve()

    def test_item_and_kama_requirements_are_not_waived(self):
        self.destination.update(item_reference=7, cyW=1)
        resolved = self.resolve()
        self.assertEqual(resolved["native_destination"]["item_reference"], 7)
        self.assertEqual(resolved["native_destination"]["cyW"], 1)
        self.destination.update(item_reference=0, cyW=0, cyX=10)
        with self.assertRaisesRegex(ValueError, "kama transaction"):
            self.resolve()
