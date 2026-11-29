from contextlib import contextmanager
import copy
from dataclasses import asdict
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from wakfu_server import dungeon_instances, owned_object_trials


def native_route_payload(route):
    payload = asdict(route)
    payload.pop("context_route_key")
    payload.pop("optional_private_phase")
    if payload.get("native_template_id") is None:
        payload.pop("native_template_id", None)
    return payload


class RuntimeRouteTests(unittest.TestCase):
    def setUp(self):
        self.previous = dungeon_instances._ROUTES
        self.addCleanup(setattr, dungeon_instances, "_ROUTES", self.previous)
        self.row = None
        self.store = Mock()
        self.store.connection = self.connection
        self.active = []
        self.native = native_route_payload(
            dungeon_instances._load_routes()["jalato_normal"]
        )

    @contextmanager
    def connection(self):
        db = Mock()
        db.execute.return_value.fetchone.return_value = self.row
        db.execute.return_value.fetchall.return_value = self.active
        yield db

    def install(self, routes):
        self.row = dict(value=dict(schema_version=1, routes=routes))
        return dungeon_instances.load_runtime_routes(self.store)

    def test_exact_native_identity_loaded_under_generic_key(self):
        route = dict(self.native, key="generic_route")
        self.install([route])
        self.assertEqual(
            route["template_id"], dungeon_instances.route("generic_route").template_id
        )
        self.assertEqual(
            "generic_route",
            dungeon_instances.route_for_entry(
                route["entry_map_id"], route["entry_object_id"], route["destination_id"]
            ).key,
        )
        with self.assertRaises(ValueError):
            dungeon_instances.route("jalato_normal")

    def test_absent_setting_restores_catalog_defaults(self):
        self.install([dict(self.native, key="temporary")])
        self.row = None
        dungeon_instances.load_runtime_routes(self.store)
        self.assertEqual("jalato_normal", dungeon_instances.route("jalato_normal").key)

    def test_bad_native_identity_never_publishes_partial_registry(self):
        original = dungeon_instances._ROUTES
        wrong = dict(self.native, key="bad", template_id=self.native["template_id"] + 1)
        with self.assertRaises(RuntimeError):
            self.install([wrong])
        self.assertIs(original, dungeon_instances._ROUTES)

    def test_duplicate_native_entrance_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "Duplicate dungeon native entrance"):
            self.install([self.native, dict(self.native, key="other")])

    def test_optional_private_trial_preserves_explicit_native_gate(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_object_trial_profiles"
            / "enurado-attic-863.configuration.json"
        )
        configuration = json.loads(source.read_text())
        key = configuration["route"]["key"]
        self.active = [{"route_key": key, "policy_version": 1}]
        with patch(
            "wakfu_server.dungeon_runtime_config.pinned_configuration",
            return_value=configuration,
        ):
            dungeon_instances.load_runtime_routes(self.store)
            route = dungeon_instances.route_for_entry(843, 22394, 1700)
            self.assertEqual(route.key, key)
            self.assertEqual(route.optional_private_phase, (1985, 4008))
            self.assertEqual(route.criterion, configuration["route"]["criterion"])
            configuration["topology"]["owned_object_trials"].pop(
                "enforce_native_entry_criterion"
            )
            with self.assertRaisesRegex(ValueError, "Optional private entry"):
                dungeon_instances.load_runtime_routes(self.store)
            self.assertIs(dungeon_instances.route(key), route)

    def test_direct_story_configuration_registers_its_trial_map(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_story_profiles"
            / "pandora-trophy-defense-842.configuration.json"
        )
        configuration = json.loads(source.read_text())
        self.active = [
            {"route_key": configuration["route"]["key"], "policy_version": 1}
        ]
        with patch.object(owned_object_trials, "_RUNTIME_MAPS", frozenset()), patch(
            "wakfu_server.dungeon_runtime_config.pinned_configuration",
            return_value=configuration,
        ):
            self.addCleanup(owned_object_trials.trial_maps.cache_clear)
            owned_object_trials.trial_maps.cache_clear()
            self.assertNotIn(842, owned_object_trials.trial_maps())
            dungeon_instances.load_runtime_routes(self.store)
            self.assertIn(842, owned_object_trials.trial_maps())
            self.assertNotIn(840, owned_object_trials.trial_maps())

    def test_malformed_and_empty_installed_setting_fail_closed(self):
        for value in [
            None,
            {},
            dict(schema_version=True, routes=[self.native]),
            dict(schema_version=1, routes=[]),
            dict(schema_version=1, routes=None),
        ]:
            with self.subTest(value=value), self.assertRaises(RuntimeError):
                self.row = dict(value=value)
                dungeon_instances.load_runtime_routes(self.store)
