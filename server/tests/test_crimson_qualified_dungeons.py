"""Exercise the qualified Crimson dungeon consumer against exact native metadata."""

import json
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import patch

from wakfu_server.achievements import crimson_dungeon_wins as crimson
from wakfu_server.achievements import mission_toolkit_contract
from wakfu_server.paths import SERVER_ROOT


PACKAGE = SERVER_ROOT / "wakfu_server"


class QualifiedCrimsonDungeons(TestCase):
    def setUp(self):
        self.character = {
            "id": 13,
            "account_id": 15,
            "map_id": 456,
            "instance_id": 18,
            "level": 245,
        }
        self.actor = SimpleNamespace(
            controlled=True, owner_id=15, team=0, effective_level=170
        )
        self.fight = SimpleNamespace(
            id=331, phase="finished", actors={13: self.actor}, winner=0
        )
        self.prior = {"running": [5718], "completed": [5717], "objectives": []}
        self.receipt = {
            "instance_id": 18,
            "selection_revision": 3,
            "snapshot": {
                "schema_version": 1,
                "instance_id": 18,
                "selection_revision": 3,
                "profile_key": "original",
                "stasis_level": 5,
            },
        }
        self.native = {
            "difficulty_available": True,
            "profile_key": "original",
            "native_level": 156,
            "minimum_stasis": 1,
        }
        self.event = {
            "fight_id": 331,
            "completed_dungeon_id": 149,
            "original_breeds": [4924],
        }
        self.db, self.store = object(), object()

    def settle(self):
        return crimson.settle(
            self.db, self.store, self.character, self.fight, self.event, self.prior
        )

    def authority(self):
        return (
            patch.object(crimson, "_final", return_value=self.receipt),
            patch.object(
                crimson.dungeon_difficulty, "definition", return_value=self.native
            ),
            patch.object(crimson.mission_toolkit, "settle", return_value=["journal"]),
        )

    def test_exact_four_native_profile_bindings(self):
        conversation_path = PACKAGE / "maps/native_quest_conversation_contracts.json"
        definitions = json.loads(conversation_path.read_bytes())["definitions"]
        definition = next(row for row in definitions if row["d"] == 5718)
        self.assertIn("IsAchievementComplete(5717)", definition["cjI"])
        profile_path = (
            PACKAGE
            / "achievements/mission_profiles/crimson-5718-qualified-dungeons.json"
        )
        profile = json.loads(profile_path.read_bytes())
        validated = mission_toolkit_contract.validate(profile, [definition])
        for row in validated["bindings"]:
            dungeon = row["event"]["reference"]
            objective, map_id, _ = crimson.FINALS[dungeon]
            self.assertEqual((row["objective_id"], row["maps"]), (objective, [map_id]))
            self.assertEqual(row["event"]["kind"], crimson.EVENT_KIND)
        self.assertEqual(
            {row["event"]["reference"] for row in validated["bindings"]},
            {149, 144, 153, 139},
        )

    def test_effective_level_boundary_and_four_final_bosses(self):
        authority, difficulty, toolkit = self.authority()
        with authority as final, difficulty, toolkit as settle:
            for dungeon, (_, map_id, boss) in crimson.FINALS.items():
                self.character["map_id"] = map_id
                self.event.update(completed_dungeon_id=dungeon, original_breeds=[boss])
                self.assertEqual(self.settle(), ["journal"])
                final.assert_called_with(self.db, self.character, 331, dungeon)
                settle.assert_called_with(
                    self.db,
                    self.store,
                    self.character,
                    token="fight:331",
                    kind=crimson.EVENT_KIND,
                    reference=dungeon,
                )
            for field, wrong in (
                ("stasis_level", 4),
                ("selection_revision", 99),
                ("profile_key", "foreign"),
            ):
                with patch.dict(self.receipt["snapshot"], {field: wrong}):
                    self.assertEqual(self.settle(), [])
            self.actor.effective_level = 171
            self.assertEqual(self.settle(), [])
            self.actor.effective_level = 169
            self.receipt["snapshot"]["stasis_level"] = 6
            self.assertEqual(self.settle(), ["journal"])

    def test_unowned_incomplete_and_forged_qualification_are_rejected(self):
        authority, difficulty, toolkit = self.authority()
        with authority as final, difficulty, toolkit as settle:
            for patch_in in (
                patch.dict(self.prior, {"running": []}),
                patch.dict(self.prior, {"completed": []}),
                patch.dict(self.prior, {"objectives": [11712]}),
                patch.dict(self.character, {"map_id": 301}),
                patch.dict(self.character, {"instance_id": 0}),
                patch.dict(self.event, {"original_breeds": [2018]}),
                patch.dict(self.event, {"completed_dungeon_id": None}),
                patch.dict(self.event, {"fight_id": 332}),
                patch.object(self.actor, "owner_id", 12),
                patch.object(self.actor, "team", 1),
            ):
                with patch_in:
                    self.assertEqual([], self.settle())
            final.assert_not_called()
            final.return_value = None
            self.assertEqual([], self.settle())
            settle.assert_not_called()


if __name__ == "__main__":
    main()
