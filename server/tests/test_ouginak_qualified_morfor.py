"""Verify Bay Toven's exact frozen combat outcome gate."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from wakfu_server.achievements import ouginak_dungeon_wins as ouginak


class QualifiedMorforTest(TestCase):
    def setUp(self):
        self.character = {"id": 13, "account_id": 15, "map_id": 901, "instance_id": 18}
        self.actor = SimpleNamespace(
            controlled=True, owner_id=15, team=0, effective_level=35
        )
        self.fight = SimpleNamespace(
            id=331, phase="finished", actors={13: self.actor}, winner=0, events=[]
        )
        self.event = {
            "fight_id": 331,
            "completed_dungeon_id": 89,
            "original_breeds": [3215, 3216],
        }
        self.before = {"running": [3881], "objectives": [8267, 8231]}
        self.snapshot = {
            "schema_version": 1,
            "instance_id": 18,
            "selection_revision": 3,
            "profile_key": "original-morfor",
            "stasis_level": 2,
        }
        self.final = self.enterContext(
            patch.object(
                ouginak,
                "_final",
                return_value={
                    "instance_id": 18,
                    "selection_revision": 3,
                    "snapshot": self.snapshot,
                },
            )
        )
        self.enterContext(
            patch.object(
                ouginak.dungeon_difficulty,
                "definition",
                return_value={
                    "difficulty_available": True,
                    "profile_key": "original-morfor",
                    "native_level": 21,
                    "minimum_stasis": 1,
                },
            )
        )
        self.credit = self.enterContext(
            patch.object(ouginak.mission_toolkit, "settle", return_value=["journal"])
        )
        self.db, self.store = object(), object()

    def settle(self):
        return ouginak.settle(
            self.db, self.store, self.character, self.fight, self.event, self.before
        )

    def test_qualified_final_and_reward_retry(self):
        self.assertEqual(self.settle(), ["journal"])
        self.final.assert_called_once_with(self.db, self.character, 331, 89)
        self.credit.assert_called_once_with(
            self.db,
            self.store,
            self.character,
            token="fight:331",
            kind=ouginak.EVENT_KIND,
            reference=89,
        )
        self.before["objectives"].append(8232)
        self.assertEqual(self.settle(), [])
        self.credit.assert_called_once()

    def test_only_qualified_boss_outcome_for_selected_owner(self):
        for invalid in (
            patch.dict(self.before, running=[]),
            patch.dict(self.before, objectives=[8267]),
            patch.dict(self.event, original_breeds=[3215]),
            patch.dict(self.event, original_breeds=[3216, 3216]),
            patch.dict(self.event, completed_dungeon_id=6),
            patch.dict(self.character, instance_id=0),
            patch.object(self.actor, "effective_level", 36),
            patch.object(self.actor, "owner_id", 16),
            patch.object(self.actor, "pve_withdrawn", True, create=True),
            patch.object(self.final, "return_value", None),
            patch.dict(self.snapshot, stasis_level=1),
            patch.dict(self.snapshot, selection_revision=4),
        ):
            with self.subTest(invalid=invalid), invalid:
                self.assertEqual(self.settle(), [])
        self.credit.assert_not_called()

    def test_authorized_win_command_preserves_frozen_difficulty_requirement(self):
        outcome = {
            "kind": "administrative_outcome",
            "command": "!winfight",
            "account_id": 15,
            "character_id": 13,
            "winner": 0,
        }
        self.fight.events = [outcome]
        self.assertEqual(self.settle(), ["journal"])
        with patch.dict(self.snapshot, stasis_level=1):
            self.assertEqual(self.settle(), [])
        outcome["account_id"] = 16
        self.assertEqual(self.settle(), [])
        self.credit.assert_called_once()
