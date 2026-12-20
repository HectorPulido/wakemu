import copy
import unittest
from collections import OrderedDict
from types import SimpleNamespace
from unittest.mock import patch

from wakfu_server import dungeon_runtime_config
from wakfu_server.dungeon_runtime_config import (
    prepare_configuration,
    plan_from_configuration,
    level_selector,
    pinned_configuration,
    canonical_hash,
)


class PinnedRows:
    def __init__(self, config, host="first"):
        self.info = SimpleNamespace(host=host, port=5432, dbname="world", user="game")
        self.config = config
        self.revision = "row-1"
        self.loads = 0

    def execute(self, sql, params):
        revision, route, version = params
        if (route, version) != ("test", 1):
            raise AssertionError("Unexpected pinned row")
        if self.config is None:
            return SimpleNamespace(fetchone=lambda: None)
        value = None
        if self.revision != revision:
            self.loads += 1
            value = copy.deepcopy(self.config)
        return SimpleNamespace(
            fetchone=lambda: dict(revision=self.revision, value=value)
        )


class RuntimeConfigTests(unittest.TestCase):
    def setUp(self):
        self.route = dict(
            key="test", definition_id=90, template_id=91, start_map_id=1086
        )
        monster = dict(
            name="Native",
            ref_id=1,
            count=3,
            role="monster",
            native_min_level=8,
            native_max_level=12,
            guide_min_level=None,
            guide_max_level=None,
        )
        self.plan = dict(
            slug="test",
            source_url="https://example.test",
            source_sha256="a" * 64,
            document_sha256="b" * 64,
            definition_id=90,
            template_id=91,
            asset_map_id=1086,
            diagnostics=[],
            roster_ready=True,
            rooms=[dict(order=1, diagnostics=[], monsters=[monster])],
        )
        self.topology = dict(
            asset_map_id=1086,
            rooms=[dict(order=1, anchor=[0, 0, 0], cells=[[0, 0, 0], [1, 0, 0]])],
            doors=[],
        )

    def configuration(self):
        return prepare_configuration(
            self.plan,
            self.topology,
            self.route,
            version=1,
            provenance="explicit local-policy:test",
        )

    def test_configuration_preserves_plan_and_explicit_local_policy(self):
        config = self.configuration()
        self.assertEqual(plan_from_configuration(config).rooms[0].monsters[0].ref_id, 1)
        self.assertEqual(config["context_policy"]["allowed_ids"], [])
        self.assertFalse(config["context_policy"]["can_increase_difficulty"])
        self.assertEqual(config["context_policy"]["difficulty_level"], 2)
        self.assertEqual(
            level_selector(config)(
                {"min_level": 8, "max_level": 12}, {"min_level": 8, "max_level": 12}
            ),
            8,
        )

    def test_changed_plan_hash_rejected(self):
        config = self.configuration()
        config["compiled_plan"] = copy.deepcopy(config["compiled_plan"])
        config["compiled_plan"]["rooms"][0]["monsters"][0]["count"] = 4
        with self.assertRaises(ValueError):
            plan_from_configuration(config)

    def test_native_grade_changes_rejected(self):
        with self.assertRaises(ValueError):
            level_selector(self.configuration())(
                {"min_level": 9, "max_level": 12}, {"min_level": 8, "max_level": 12}
            )

    def test_route_identity_conflict_rejected(self):
        self.route["template_id"] = 92
        with self.assertRaises(ValueError):
            self.configuration()

    def test_unresolved_roster_rejected(self):
        self.plan["rooms"][0]["monsters"][0]["count"] = None
        with self.assertRaises(ValueError):
            self.configuration()

    def test_non_native_anchor_rejected(self):
        self.topology["rooms"][0]["anchor"] = [99, 0, 0]
        with self.assertRaises(ValueError):
            self.configuration()

    def test_configuration_normalizes_json_keys_before_hashing_and_copies_inputs(self):
        self.topology["progression_metadata"] = {2: "second", 10: "tenth"}
        config = self.configuration()
        expected = copy.deepcopy(config)
        self.plan["rooms"][0]["monsters"][0]["count"] = 7
        self.route["key"] = "mutated-after-freeze"
        self.topology["progression_metadata"][2] = "mutated-after-freeze"
        self.assertEqual(config, expected)
        self.assertEqual(
            {"2": "second", "10": "tenth"}, config["topology"]["progression_metadata"]
        )
        self.assertEqual(
            config["evidence_hashes"]["topology"],
            canonical_hash(config["topology"]),
        )

    def test_reconnect_loads_pinned_version_without_active_pointer(self):
        config = self.configuration()

        class Cursor:
            def fetchone(self):
                return {"value": config}

        class Database:
            def execute(self, sql, values):
                if values != ("test", 1):
                    raise AssertionError(
                        "Reconnect queried global active configuration"
                    )
                return Cursor()

        self.assertEqual(
            pinned_configuration(Database(), "test", 1, expected_plan_hash="b" * 64),
            config,
        )
        with self.assertRaises(ValueError):
            pinned_configuration(Database(), "test", 1, expected_plan_hash="c" * 64)

    @patch.object(dungeon_runtime_config, "_PINNED", new_callable=OrderedDict)
    def test_repeated_pin_shares_only_geometry_and_rechecks_run_hash(self, cache):
        self.topology["exploration_geometry"] = dict(
            cells=[[0, 0, 0], [1, 0, 0]], edges=[[[0, 0, 0], [1, 0, 0]]]
        )
        db = PinnedRows(self.configuration())
        first = pinned_configuration(db, "test", 1)
        geometry = first["topology"]["exploration_geometry"]
        with self.assertRaises(TypeError):
            geometry["edges"][0][0][0] = 7
        first["topology"]["rooms"][0]["cells"].clear()
        first["compiled_plan"]["rooms"][0]["monsters"][0]["count"] = 99
        first["route"]["key"] = "another instance"
        with patch.object(
            dungeon_runtime_config, "canonical_hash", side_effect=AssertionError
        ):
            second = pinned_configuration(db, "test", 1, expected_plan_hash="b" * 64)
            with self.assertRaisesRegex(ValueError, "differs from existing run"):
                pinned_configuration(db, "test", 1, expected_plan_hash="c" * 64)
        self.assertEqual(second, db.config)
        self.assertIs(second["topology"]["exploration_geometry"], geometry)
        self.assertEqual(db.loads, 1)
        self.assertEqual(len(cache), 1)

    @patch.object(dungeon_runtime_config, "_PINNED", new_callable=OrderedDict)
    def test_pin_revalidates_replaced_rows_and_never_masks_missing_rows(self, cache):
        db = PinnedRows(self.configuration())
        pinned_configuration(db, "test", 1)
        for key in ("route", "topology", "plan"):
            with self.subTest(key=key):
                db.revision = "replacement"
                db.config = self.configuration()
                db.config["evidence_hashes"][key] = "0" * 64
                with self.assertRaisesRegex(ValueError, "hash mismatch"):
                    pinned_configuration(db, "test", 1)
        db.config = None
        with self.assertRaisesRegex(ValueError, "missing"):
            pinned_configuration(db, "test", 1)
        self.assertEqual(len(cache), 1)

    @patch.object(dungeon_runtime_config, "_PINNED", new_callable=OrderedDict)
    def test_pin_is_source_specific_and_bounded(self, cache):
        sources = [PinnedRows(self.configuration(), host) for host in ("a", "b", "c")]
        for db in sources:
            db.config["provenance"] = db.info.host
            self.assertEqual(
                pinned_configuration(db, "test", 1)["provenance"], db.info.host
            )
        self.assertEqual(len(cache), 2)
        pinned_configuration(sources[0], "test", 1)
        self.assertEqual(sources[0].loads, 2)


if __name__ == "__main__":
    unittest.main()

    def test_larger_rosters_use_native_placement_capacity(self):
        from wakfu_server.maps.dungeon_capacity import MAX_DUNGEON_MONSTERS

        for count in (9, 10, 16, MAX_DUNGEON_MONSTERS):
            self.plan["rooms"][0]["monsters"][0]["count"] = count
            self.assertEqual(
                self.configuration()["compiled_plan"]["rooms"][0]["monsters"][0][
                    "count"
                ],
                count,
            )
        self.plan["rooms"][0]["monsters"][0]["count"] = MAX_DUNGEON_MONSTERS + 1
        with self.assertRaisesRegex(ValueError, "placement capacity"):
            self.configuration()
