"""The cemetery's existing three-way gate retains its exact owned phases."""

from copy import deepcopy
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import patch

from wakfu_server import dungeon_criteria, owned_story_generic_entry as entry
from wakfu_server import owned_story_generic_return as returns
from wakfu_server.dungeon_achievement_authority import queries_from_state


MAPS = Path(__file__).resolve().parents[1] / "wakfu_server" / "maps"
CEMETERY = json.loads(
    (
        MAPS / "owned_story_profiles" / "ohwymi-cemetery-801.configuration.json"
    ).read_text()
)
PASSAGE = json.loads(
    (
        MAPS / "owned_object_trial_profiles" / "ohwymi-passage-802.configuration.json"
    ).read_text()
)
PASSAGE_ENTRY = PASSAGE["route"]["native_generic_entry"]
LOWER = CEMETERY["topology"]["owned_story_controller"]["generic_returns"][0]["entry"]


class OhwymiCemeteryBranchTests(unittest.TestCase):
    def setUp(self):
        from wakfu_server import world_static

        sources = (PASSAGE_ENTRY["source"], LOWER["source"])
        objects = patch.object(world_static, "objects", return_value=sources)
        approaches = patch.object(entry, "validate_approaches")
        objects.start()
        approaches.start()
        self.addCleanup(objects.stop)
        self.addCleanup(approaches.stop)

    def test_only_explicit_reviewed_three_way_shapes_can_enter(self):
        _, _, _, native, target, facing = entry.validate_entry(PASSAGE_ENTRY)
        self.assertEqual(native["action_reference"], 537)
        self.assertEqual(
            target, {"map_id": 802, "instance_id": 0, "x": -3, "y": 0, "z": -5}
        )
        self.assertEqual(facing, 1)

        legacy_shape = deepcopy(PASSAGE_ENTRY)
        del legacy_shape["native_branch"]
        with self.assertRaisesRegex(ValueError, "two free immediate"):
            entry.validate_entry(legacy_shape)

        paid = deepcopy(PASSAGE_ENTRY)
        paid["program"]["groups"][0]["cod"] = 1234
        with self.assertRaisesRegex(ValueError, "distinct free immediate effects"):
            entry.validate_entry(paid)

    def test_lower_opening_keeps_completed_descent_predicate(self):
        with patch(
            "wakfu_server.combat_geometry.published_geometry",
            return_value=type("Terrain", (), {"cells": {(0, 0, 0)}})(),
        ):
            selected = returns.selection(CEMETERY, struct.pack(">qHH", 22012, 0, 0))
        self.assertEqual(selected["effect"]["action_reference"], 566)
        self.assertEqual(
            selected["target"],
            {"map_id": 796, "instance_id": 0, "x": 0, "y": 0, "z": 0},
        )
        with self.assertRaisesRegex(ValueError, "explicit literal coordinate join"):
            entry.validate_entry(LOWER)

        for completed in ([], [1760]):
            with self.subTest(completed=completed):
                ledger = dict(running=[], completed=completed, objectives=[], active=[])
                self.assertEqual(
                    dungeon_criteria.evaluate(
                        None,
                        selected["effect"]["criterion"],
                        character={"map_id": 801, "level": 115},
                        queries=queries_from_state(ledger),
                    ),
                    bool(completed),
                )
