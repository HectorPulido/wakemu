"""Native owned links preserve the incoming facing for the original sentinel."""

import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import dungeon_runtime, generic_transports
from wakfu_server import owned_story_controller as controller
from wakfu_server import owned_story_mechanics as mechanics
from wakfu_server import owned_story_native_links as links

PROFILES = "server/wakfu_server/maps/owned_story_profiles"


class OwnedStoryNativeFacingTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(PROFILES)
        cls.configuration = json.loads(
            (path / "zinit-vessel-1121.configuration.v2.json").read_bytes()
        )
        cls.story = cls.configuration["topology"]["owned_story_controller"]
        cls.native = json.loads(
            (path / "zinit-vessel-1121.native.v2.json").read_bytes()
        )

    def execute(self, source_id, endpoint, facing, *, direction_override=None):
        source = generic_transports.source(1121, source_id)
        target = next(
            row for row in source["destinations"] if row["destination_id"] == endpoint
        )
        self.assertEqual(target["direction"], -1)
        native = self.native
        if direction_override is not None:
            target = dict(target, direction=direction_override)
            source = dict(
                source,
                destinations=[
                    target if row["destination_id"] == endpoint else row
                    for row in source["destinations"]
                ],
            )
            native = dict(
                native,
                teleporters={**native["teleporters"], str(source_id): source},
            )
        owner = dict(
            id=369,
            account_id=293,
            map_id=1121,
            instance_id=99,
            x=int(source["x"]),
            y=int(source["y"]),
            z=int(source["z"]),
            direction=facing,
        )
        original_position = tuple(owner[key] for key in "xyz")
        expected = tuple(target[key] for key in "xyz")
        catalog_source = generic_transports.source
        db = Mock()
        db.execute.return_value.rowcount = 1
        steps = {step["id"] for step in self.story["steps"]}
        with (
            patch.object(
                generic_transports,
                "source",
                side_effect=lambda world, object_id: (
                    source
                    if (world, object_id) == (1121, source_id)
                    else catalog_source(world, object_id)
                ),
            ),
            patch.object(controller, "_scope", return_value=(self.story, steps)),
            patch.object(controller, "_settle", return_value=dict(packets=[])),
            patch.object(mechanics, "sources", return_value=native),
            patch.object(mechanics, "executor", return_value=object()),
            patch.object(
                dungeon_runtime,
                "configuration_for_instance",
                return_value=(None, self.configuration),
            ),
            patch(
                "wakfu_server.achievements.storage.load_locked",
                return_value={"completed": [3244]},
            ),
        ):
            result = links.travel(
                db,
                None,
                293,
                "owner",
                owner,
                struct.pack(">qiBi", source_id, endpoint, 0, 2),
                source_allowed=lambda actor, native_source: (
                    actor is owner and native_source["id"] == source_id
                ),
                in_fight=lambda identity: False,
            )
        self.assertTrue(result["internal"])
        self.assertTrue(result["outcome"]["applied"])
        opcode, payload = result["outcome"]["packets"][0]
        self.assertEqual(opcode, 13530)
        self.assertEqual(
            struct.unpack(">qiihBi", payload),
            (
                369,
                *expected,
                facing if direction_override is None else direction_override,
                -1,
            ),
        )
        self.assertEqual(tuple(owner[key] for key in "xyz"), expected)
        self.assertEqual(
            db.execute.call_args.args[1],
            (*expected, 369, 293, 1121, 99, *original_position),
        )

    def test_four_vessel_links_preserve_current_facing(self):
        for source, endpoint, facing in (
            (28016, 2635, 1),
            (28026, 2642, 2),
            (28027, 2650, 6),
            (28017, 2640, 7),
        ):
            with self.subTest(source=source):
                self.execute(source, endpoint, facing)

    def test_explicit_native_direction_still_wins(self):
        self.execute(28016, 2635, 1, direction_override=6)

    def test_no_facing_cannot_be_invented(self):
        with self.assertRaisesRegex(ValueError, "Malformed owned native relocation"):
            self.execute(28016, 2635, None)
