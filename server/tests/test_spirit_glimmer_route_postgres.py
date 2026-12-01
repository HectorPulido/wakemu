"""Validate the owned Spirit profile with the published native floor and actor."""

from copy import deepcopy

from postgres_case import PostgresCase
from wakfu_server import dungeon_instances, dungeon_native_flow, spirit_glimmer_route
from wakfu_server.dungeon_runtime_config import (
    active_configuration,
    install_configuration,
)
from wakfu_server.quest_instance_configuration import merge_runtime_routes


class SpiritGlimmerRoutePostgresTests(PostgresCase):
    def test_installed_solo_route_is_offer_only_with_original_return(self):
        native = dungeon_instances._load_routes()
        route = spirit_glimmer_route
        self.assertNotIn(route.ROUTE, native)
        candidate = route.configuration_candidate()
        with self.store.connection() as db:
            install_configuration(db, candidate)
            pinned = active_configuration(db, route.ROUTE)
        self.assertEqual(pinned, candidate)
        merged = merge_runtime_routes(native, [pinned])
        self.assertEqual({key: merged[key] for key in native}, native)
        selected = merged[route.ROUTE]
        self.assertTrue(selected.offer_only)
        self.assertEqual((selected.entry_map_id, selected.start_map_id), (504, 1476))
        self.assertEqual(pinned["version"], 2)
        self.assertEqual(
            dungeon_native_flow.validate_movement(
                pinned["topology"],
                {
                    "start_position": {"x": -23, "y": -11, "z": 0},
                    "end_position": {"x": -22, "y": -11, "z": 0},
                    "steps": [{"dx": 1, "dy": 0, "dz": 0}],
                },
                unlocked_room=1,
            ),
            (-22, -11, 0),
        )
        (exit_binding,) = pinned["topology"]["physical_exit_objects"]
        self.assertEqual(
            (exit_binding["source_id"], exit_binding["destination_id"]),
            (35935, 4787),
        )
        self.assertEqual(
            exit_binding["destination"], {"map_id": 504, "x": 53, "y": -28, "z": 0}
        )
        altered = deepcopy(pinned)
        altered["topology"]["physical_exit_objects"][0]["destination"]["x"] += 1
        with self.assertRaisesRegex(ValueError, "Unqualified Last Glimmer"):
            merge_runtime_routes(native, [altered])
