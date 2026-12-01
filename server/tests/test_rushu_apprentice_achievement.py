from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import (
    mission_toolkit,
    native_dungeon_achievements as achievements,
    service,
    storage,
)


class RushuApprenticeAchievementTest(unittest.TestCase):
    character = dict(id=369, account_id=293, level=230, map_id=1332, instance_id=42)
    event = dict(fight_id=1000, completed_dungeon_id=181, original_breeds=[5306])
    fight = SimpleNamespace(id=1000, events=[])
    final = {
        "rooms": [
            {
                "monsters": [
                    {
                        "ref_id": 5306,
                        "count": 1,
                        "role": "boss",
                        "min_level": 230,
                        "max_level": 230,
                    }
                ]
            }
        ]
    }

    def administrative_fight(self, issuer=369):
        return SimpleNamespace(
            id=1000,
            phase="finished",
            winner=0,
            actors={369: SimpleNamespace(controlled=True, owner_id=293, team=0)},
            events=[
                dict(
                    kind="administrative_outcome",
                    command="!winfight",
                    account_id=293,
                    character_id=issuer,
                    winner=0,
                )
            ],
        )

    def assert_final_awards_once(self, fight):
        state = dict(
            variables={},
            objectives=[],
            running=[4996],
            completed=[2192],
            tracking=[],
            recent=[],
            completion_dates={},
        )
        db = Mock()
        native = {"data": {"native": achievements.rushu_source()["definition"]}}
        db.execute.return_value.fetchone.side_effect = [self.final, native] * 2
        store = SimpleNamespace(clock=lambda: 1)
        with (
            patch.object(
                storage, "load_locked", side_effect=lambda *_: deepcopy(state)
            ),
            patch.object(
                storage,
                "store",
                side_effect=lambda _, __, updated: state.update(updated),
            ),
            patch.object(storage, "record_event", return_value=True) as record,
            patch.object(storage, "claim_reward") as claim,
            patch.object(service, "drain_rewards", return_value=[]),
            patch.object(
                mission_toolkit, "settle_completions", return_value=[]
            ) as handoff,
        ):
            packets = achievements.settle(
                db, store, self.character, self.event, fight=fight
            )
            self.assertTrue(packets)
            self.assertEqual(state["variables"], {"742": 1})
            self.assertEqual(state["objectives"], [10172])
            self.assertEqual(state["completed"], [2192, 4932])
            self.assertEqual(
                {args[4] for args, _ in claim.call_args_list}, {9232, 9233}
            )
            handoff.assert_called_once_with(db, store, self.character, [4932])
            self.assertEqual(
                db.execute.call_args_list[0].args[1],
                (
                    1000,
                    42,
                    369,
                    "native_dungeon_181",
                    181,
                    176,
                    1332,
                    1342,
                    33257,
                    4489,
                ),
            )
            self.assertEqual(
                achievements.settle(db, store, self.character, self.event, fight=fight),
                [],
            )
            record.assert_called_once()

    def test_native_win_and_qualified_winfight_award_the_same_counter_and_rewards(self):
        for fight in (self.fight, self.administrative_fight()):
            with self.subTest(events=fight.events):
                self.assert_final_awards_once(fight)

    def test_wrong_roster_route_or_operator_do_not_award(self):
        for character, event, fight, final in (
            (dict(self.character, map_id=1342), self.event, self.fight, self.final),
            (
                self.character,
                dict(self.event, original_breeds=[5306, 5306]),
                self.fight,
                self.final,
            ),
            (self.character, self.event, self.administrative_fight(370), self.final),
            (self.character, self.event, self.administrative_fight(), None),
            (self.character, self.event, self.fight, None),
        ):
            with self.subTest(
                character=character, event=event, fight=fight, final=final
            ):
                db = Mock()
                db.execute.return_value.fetchone.return_value = final
                with patch.object(storage, "load_locked") as load:
                    self.assertEqual(
                        achievements.settle(db, None, character, event, fight=fight), []
                    )
                load.assert_not_called()

    def test_level_and_2192_checked_before_any_credit(self):
        native = {"data": {"native": achievements.rushu_source()["definition"]}}
        store = SimpleNamespace(clock=lambda: 1)
        for character, completion in (
            (self.character, []),
            (dict(self.character, level=24), [2192]),
        ):
            with self.subTest(character=character, completion=completion):
                db = Mock()
                db.execute.return_value.fetchone.side_effect = [self.final, native]
                state = dict(
                    completed=completion, variables={}, objectives=[], running=[]
                )
                with (
                    patch.object(storage, "load_locked", return_value=state),
                    patch.object(storage, "record_event") as record,
                ):
                    self.assertEqual(
                        achievements.settle(
                            db, store, character, self.event, fight=self.fight
                        ),
                        [],
                    )
                record.assert_not_called()
