from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import dungeon_aguabrial_intervention as aguabrial
from wakfu_server import misty_isle_ebony as ebony


class AdministrativeDungeonQuestFinalTests(unittest.TestCase):
    def setUp(self):
        self.db = Mock()
        self.player = SimpleNamespace(controlled=True, owner_id=32, team=0)
        issuer = SimpleNamespace(controlled=True, owner_id=34, team=0)
        self.boss = SimpleNamespace(controlled=False, team=1, hp=0)
        self.fight = SimpleNamespace(
            id=80,
            phase="finished",
            winner=0,
            actors={31: self.player, 33: issuer, -81: self.boss},
            events=[
                dict(
                    kind="administrative_outcome",
                    command="!winfight",
                    account_id=34,
                    character_id=33,
                    winner=0,
                )
            ],
        )
        self.character = {"id": 31, "account_id": 32, "instance_id": 500}
        self.store = Mock()
        self.packets = [(13832, b"objective")]
        self.credit = self.enterContext(
            patch.object(aguabrial.mission_toolkit, "settle", return_value=self.packets)
        )

    def test_nox_winfight_requires_the_same_earned_score_and_participant(self):
        character = dict(self.character, map_id=1435)
        event = {"fight_id": 80, "completed_dungeon_id": 203, "original_breeds": [5664]}
        progress = {"running": [5555], "objectives": [11481]}
        self.fight.boss_score_profile = {
            "encounter_controller": ebony.NOX_SCORE.name,
            "bosses": {"-81": {"reference": 5664}},
            "minimum_score": ebony.NOX_SCORE.minimum_score,
            "player_team": 0,
            "player_ids": [31, 33],
        }
        terminal = {
            "encounter_controller": ebony.NOX_SCORE.name,
            "eligible": True,
            "survived": True,
            "boss_defeated": True,
            "winning_team": 0,
            "score": 5_000_000,
        }
        receipt = {
            "profile": deepcopy(self.fight.boss_score_profile),
            "terminal": terminal,
            "score": terminal["score"],
        }
        for row in (
            None,
            dict(receipt, score=4_999_999, terminal=dict(terminal, score=4_999_999)),
            dict(receipt, terminal=dict(terminal, boss_defeated=False)),
            receipt,
        ):
            with self.subTest(receipt=row):
                self.db.execute.return_value.fetchone.return_value = row
                self.assertEqual(
                    ebony.settle(
                        self.db, self.store, character, self.fight, event, progress
                    ),
                    self.packets if row is receipt else [],
                )
        self.assertEqual(self.db.execute.call_args.args[1], (80, 31, 32, 0, 500))
        self.fight.events[0]["account_id"] = 99
        self.assertEqual(
            ebony.settle(self.db, self.store, character, self.fight, event, progress),
            [],
        )
        self.credit.assert_called_once_with(
            self.db,
            self.store,
            character,
            "ebony-final:80",
            "generic_action_completed",
            11482,
        )

    def test_aguabrial_winfight_requires_the_exact_paid_competitive_final(self):
        character = dict(self.character, map_id=1130)
        event = {
            "fight_id": 80,
            "completed_dungeon_id": 126,
            "original_monsters": [[-81, 5165]],
        }
        selection = {
            "instance": 500,
            "dungeon": 126,
            "map_id": 1130,
            "object_id": 32429,
            "item": 27922,
            "actor": -81,
            "stasis": 2,
            "effective_max": 200,
            "room": 2,
            "group_id": 600,
        }
        for receipt in (
            (None,),
            ({"payload": dict(selection, stasis=1)},),
            ({"payload": dict(selection, actor=-82)},),
            ({"payload": selection}, None),
        ):
            with self.subTest(receipt=receipt):
                self.db.execute.return_value.fetchone.side_effect = receipt
                self.assertEqual(
                    aguabrial.settle(self.db, self.store, character, self.fight, event),
                    [],
                )
        self.boss.hp = 1
        self.db.execute.return_value.fetchone.side_effect = [{"payload": selection}]
        self.assertEqual(
            aguabrial.settle(self.db, self.store, character, self.fight, event), []
        )
        self.boss.hp = 0
        self.db.execute.return_value.fetchone.side_effect = [{"payload": selection}, {}]
        self.assertEqual(
            aguabrial.settle(self.db, self.store, character, self.fight, event),
            self.packets,
        )
        self.assertEqual(self.db.execute.call_args.args[1], (500, 80, 2, 600))
        self.credit.assert_called_once_with(
            self.db,
            self.store,
            character,
            token="fight:80",
            kind="aguabrial_intervention_final",
            reference=9985,
        )
