import struct
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tools.install_mission_bundle import load_bundle
from tools.publish_native_generic_rewards import _records
from wakfu_server import native_generic_rewards as service
from wakfu_server.combat_geometry import published_geometry

MANIFEST = (
    Path(__file__).resolve().parents[2]
    / "agents_docs/reports/mission-take2-20261216/frigost-hot-instructions.json"
)


class HotInstructionsTests(unittest.TestCase):
    def setUp(self):
        self.entry = load_bundle(MANIFEST)["entries"][0]["document"]["entries"][0]

    def test_original_machine_grants_one_sheet_without_a_shard(self):
        program, effects, placement, tables = _records(self.entry)
        rule = dict(
            program, **placement, effects=effects, approaches=self.entry["approaches"]
        )
        service._source(rule)
        self.assertTrue(
            set(map(tuple, rule["approaches"])) <= published_geometry(507).cells
        )
        self.assertEqual(rule["lifecycle_mode"], "ONCE_PER_CHARACTER_RECONSTRUCTED")
        db = Mock()
        db.execute.return_value.fetchone.return_value = tables[2298]
        self.assertEqual(service._payment(db, None, {}, rule), ({}, [], []))
        self.assertEqual(
            service._products(db, effects[0], allowed=lambda s: not s), {16471: 1}
        )

    def test_reject_changed_second_action_or_loot(self):
        group = self.entry["program"]["groups"][0]
        action = group["actions"][0]
        leaf = self.entry["loot_tables"]["2298"]["payload"]["gBN"][0]
        for target, changes in (
            (action, {"wire_action": 0}),
            (group, {"cod": 15862, "coe": 1}),
            (action["effects"][0], {"action_reference": 274}),
            (leaf, {"aAi": 15862}),
            (leaf, {"cqy": 2, "cqz": 2}),
            (self.entry, {"approaches": [[-6, -57, -2]]}),
        ):
            with self.subTest(changes=changes), patch.dict(target, changes):
                with self.assertRaises(ValueError):
                    _records(self.entry)

    def test_only_free_public_request_at_the_machine_reaches_the_sheet(self):
        rule, _, _, _ = _records(self.entry)
        rule["approaches"] = self.entry["approaches"]
        db, store = Mock(), Mock()
        db.execute.return_value.fetchone.return_value = None
        owner = dict(id=7, map_id=507, instance_id=0, x=-4, y=-57, z=-2)

        def select(character, wire=1, parameter=0):
            store.character.return_value = character
            body = struct.pack(">qHH", 18153, wire, parameter)
            return service._target(store, db, 2, 1, character, body)

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(service, "_rule", return_value=rule),
            patch.object(service, "_source"),
        ):
            self.assertEqual(select(owner), (owner, rule, 18153))
            for character, wire, parameter in (
                (owner, 0, 0),
                (owner, 1, 1),
                (dict(owner, instance_id=5), 1, 0),
                (dict(owner, x=-6), 1, 0),
            ):
                with self.assertRaises(ValueError):
                    select(character, wire, parameter)
