from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.achievements import (
    mission_toolkit,
    native_dungeon_achievements,
    service,
    storage,
)


class MoonApprenticeAchievementTest(TestCase):
    character = {"id": 369, "level": 185, "map_id": 1056, "instance_id": 42}
    event = {"fight_id": 1000, "completed_dungeon_id": 111, "original_breeds": [3870]}
    fight = SimpleNamespace(id=1000, events=[])
    roster = {
        "ref_id": 3870,
        "count": 1,
        "role": "boss",
        "min_level": 185,
        "max_level": 185,
    }

    def admin_fight(self, turn_id, issuer=369):
        return SimpleNamespace(
            id=1000,
            turn_id=turn_id,
            phase="finished",
            winner=0,
            actors={
                369: SimpleNamespace(controlled=True, owner_id=293, team=0),
            },
            events=[
                dict(
                    kind="administrative_outcome",
                    command="!winfight",
                    account_id=293,
                    character_id=issuer,
                    winner=0,
                ),
            ],
        )

    def assert_completed_once(self, fight):
        original = dict(
            variables={},
            objectives=[],
            running=[],
            completed=[],
            tracking=[],
            recent=[],
            completion_dates={},
        )
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [
            {"rooms": [{"monsters": [self.roster]}]},
            {
                "data": {
                    "native": native_dungeon_achievements.moon_source()["definition"]
                }
            },
            {"rooms": [{"monsters": [self.roster]}]},
            {
                "data": {
                    "native": native_dungeon_achievements.moon_source()["definition"]
                }
            },
        ]
        store = SimpleNamespace(clock=lambda: 1)
        with (
            patch.object(
                storage, "load_locked", side_effect=lambda *_: deepcopy(original)
            ),
            patch.object(
                storage,
                "store",
                side_effect=lambda _, __, state: original.update(deepcopy(state)),
            ),
            patch.object(storage, "record_event", return_value=True) as record,
            patch.object(storage, "claim_reward") as claim,
            patch.object(service, "drain_rewards", return_value=[]),
            patch.object(
                mission_toolkit, "settle_completions", return_value=[]
            ) as handoff,
        ):
            packets = native_dungeon_achievements.settle(
                db, store, self.character, self.event, fight=fight
            )
            self.assertTrue(packets)
            self.assertEqual(original["variables"], {"532": 1})
            self.assertEqual(original["objectives"], [5757])
            self.assertEqual(original["completed"], [2859])
            self.assertEqual(
                {args[4] for args, _ in claim.call_args_list}, {4438, 4439}
            )
            handoff.assert_called_once_with(db, store, self.character, [2859])
            self.assertEqual(
                native_dungeon_achievements.settle(
                    db, store, self.character, self.event, fight=fight
                ),
                [],
            )
            record.assert_called_once()

    def test_exact_durable_victory_earns_counter_rewards_and_handoff_once(self):
        self.assert_completed_once(self.fight)

    def test_admitted_placement_admin_victory_earns_same_achievement_once(self):
        self.assert_completed_once(self.admin_fight(0))

    def test_wrong_roster_unowned_admin_and_missing_final_fail_closed(
        self,
    ):
        cases = (
            (
                self.character,
                dict(self.event, original_breeds=[3870, 3870]),
                self.fight,
                None,
            ),
            (dict(self.character, map_id=999), self.event, self.fight, None),
            (self.character, self.event, self.admin_fight(1, issuer=123), None),
            (self.character, self.event, self.admin_fight(0), None),
            (
                self.character,
                self.event,
                self.fight,
                {
                    "rooms": [
                        {
                            "monsters": [
                                dict(self.roster, min_level=184),
                            ]
                        }
                    ]
                },
            ),
        )
        for character, event, fight, durable in cases:
            with self.subTest(
                character=character, event=event, fight=fight, durable=durable
            ):
                db = Mock()
                db.execute.return_value.fetchone.return_value = durable
                with patch.object(storage, "load_locked") as progress:
                    self.assertEqual(
                        native_dungeon_achievements.settle(
                            db, None, character, event, fight=fight
                        ),
                        [],
                    )
                    progress.assert_not_called()
