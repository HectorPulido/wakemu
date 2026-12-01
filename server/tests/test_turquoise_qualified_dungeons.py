"""Check the exact, at-level victories offered by Juspark."""

import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from wakfu_server.achievements import mission_toolkit_contract
from wakfu_server.achievements import turquoise_dungeon_wins as turquoise
from wakfu_server.paths import SERVER_ROOT


class QualifiedTurquoiseDungeons(TestCase):
    def setUp(self):
        self.character = {"id": 13, "account_id": 15, "map_id": 1281, "instance_id": 18}
        self.actor = SimpleNamespace(
            controlled=True, owner_id=15, team=0, effective_level=215
        )
        self.fight = SimpleNamespace(
            id=331, phase="finished", actors={13: self.actor}, winner=0
        )
        self.event = {
            "fight_id": 331,
            "completed_dungeon_id": 161,
            "original_breeds": [5176],
        }
        self.before = {"running": [4881], "completed": [4830], "objectives": []}
        self.snapshot = {
            "schema_version": 1,
            "instance_id": 18,
            "selection_revision": 3,
            "profile_key": "original",
            "stasis_level": 3,
        }
        self.final = self.enterContext(
            patch.object(
                turquoise,
                "_final",
                return_value={
                    "instance_id": 18,
                    "selection_revision": 3,
                    "snapshot": self.snapshot,
                },
            )
        )
        self.difficulty = self.enterContext(
            patch.object(
                turquoise.dungeon_difficulty,
                "definition",
                return_value={
                    "difficulty_available": True,
                    "profile_key": "original",
                    "native_level": 201,
                    "minimum_stasis": 1,
                },
            )
        )
        self.credit = self.enterContext(
            patch.object(turquoise.mission_toolkit, "settle", return_value=["journal"])
        )
        self.db, self.store = object(), object()

    def settle(self):
        return turquoise.settle(
            self.db, self.store, self.character, self.fight, self.event, self.before
        )

    def test_profile_binds_only_the_five_original_objectives(self):
        path = (
            SERVER_ROOT
            / "wakfu_server/achievements/mission_profiles"
            / "turquoise-4881-qualified-dungeons.json"
        )
        profile = json.loads(path.read_bytes())
        bindings = profile["bindings"]
        expected = {
            161: (10110, 1281),
            163: (10111, 1283),
            155: (10112, 1256),
            159: (10113, 1271),
            166: (10119, 1296),
        }
        self.assertEqual(len(bindings), len(expected))
        self.assertEqual(
            {
                row["event"]["reference"]: (row["objective_id"], row["maps"][0])
                for row in bindings
            },
            expected,
        )
        for row in bindings:
            self.assertEqual(row["event"]["kind"], turquoise.EVENT_KIND)
            self.assertEqual(row["quest_id"], 4881)
        mission_toolkit_contract.validate(
            profile,
            [
                {
                    "d": 4881,
                    "native_class": "aJM",
                    "aqb": False,
                    "cjJ": [{"d": objective} for objective, _ in expected.values()],
                }
            ],
        )

    def test_all_finals_credit_exactly_at_their_modulation_cap(self):
        for dungeon, native_level, cap in (
            (161, 201, 215),
            (163, 201, 215),
            (155, 171, 185),
            (159, 186, 200),
            (166, 201, 215),
        ):
            with self.subTest(dungeon=dungeon):
                _, map_id, boss = turquoise.FINALS[dungeon]
                self.character["map_id"] = map_id
                self.actor.effective_level = cap
                self.difficulty.return_value["native_level"] = native_level
                self.event.update(completed_dungeon_id=dungeon, original_breeds=[boss])
                self.assertEqual(["journal"], self.settle())
                self.final.assert_called_with(self.db, self.character, 331, dungeon)
                self.credit.assert_called_with(
                    self.db,
                    self.store,
                    self.character,
                    token="fight:331",
                    kind=turquoise.EVENT_KIND,
                    reference=dungeon,
                )
                self.actor.effective_level = cap + 1
                self.assertEqual([], self.settle())

    def test_rejects_wrong_owner_stage_difficulty_and_journal_state(self):
        for invalid in (
            patch.dict(self.before, running=[]),
            patch.dict(self.before, completed=[]),
            patch.dict(self.before, objectives=[10110]),
            patch.dict(self.character, map_id=1283),
            patch.dict(self.character, instance_id=0),
            patch.dict(self.event, original_breeds=[5188]),
            patch.dict(self.event, original_breeds=[5176, 5176]),
            patch.dict(self.event, completed_dungeon_id=None),
            patch.dict(self.event, fight_id=332),
            patch.object(self.fight, "phase", "active"),
            patch.object(self.actor, "owner_id", 16),
            patch.object(self.actor, "team", 1),
            patch.object(self.actor, "pve_withdrawn", True, create=True),
            patch.dict(self.snapshot, stasis_level=2),
            patch.dict(self.snapshot, selection_revision=1),
        ):
            with invalid:
                self.assertEqual([], self.settle())
        self.final.return_value = None
        self.assertEqual([], self.settle())
        self.credit.assert_not_called()
