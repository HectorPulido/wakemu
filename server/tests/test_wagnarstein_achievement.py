from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import native_dungeon_achievements, service, storage


class WagnarsteinAchievementTest(unittest.TestCase):
    character = dict(id=385, account_id=311, level=241, map_id=330, instance_id=49)
    event = dict(fight_id=1000, completed_dungeon_id=49, original_breeds=[1827, 1836])
    fight = SimpleNamespace(id=1000)
    final = {
        "rooms": [
            {},
            {},
            {
                "monsters": [
                    {"ref_id": 1827, "count": 1, "role": "monster"},
                    {"ref_id": 1836, "count": 1, "role": "boss"},
                ]
            },
        ]
    }

    def setUp(self):
        source = native_dungeon_achievements.source(
            native_dungeon_achievements.WAGNAR_SOURCE
        )
        self.native = {"data": {"native": source["definition"]}}
        self.store = SimpleNamespace(clock=lambda: 1)

    def test_final_grants_exact_prerequisite_and_reward_once(self):
        state = dict(
            variables={},
            objectives=[],
            running=[],
            completed=[2192],
            tracking=[],
            recent=[],
            completion_dates={},
        )
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [self.final, self.native] * 2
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
        ):
            packets = native_dungeon_achievements.settle(
                db, self.store, self.character, self.event, fight=self.fight
            )
            self.assertTrue(packets)
            self.assertEqual(state["objectives"], [5241])
            self.assertEqual(state["completed"], [2192, 2650])
            self.assertEqual(claim.call_args.args[1:5], (385, 2650, "once", 5053))
            self.assertEqual(claim.call_args.args[5]["ckl"], [21003, 10])
            self.assertEqual(
                db.execute.call_args_list[0].args[1],
                (1000, 49, 385, "native_dungeon_49", 49, 47, 330, 1232, 30694, 720),
            )
            self.assertEqual(
                native_dungeon_achievements.settle(
                    db, self.store, self.character, self.event, fight=self.fight
                ),
                [],
            )
            record.assert_called_once()
            claim.assert_called_once()

    def test_missing_allegiance_or_unqualified_final_gets_no_award(self):
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [self.final, self.native, None]
        with (
            patch.object(
                storage,
                "load_locked",
                return_value={"running": [], "completed": [], "objectives": []},
            ),
            patch.object(storage, "record_event") as record,
        ):
            for event in (
                self.event,
                self.event,
                dict(self.event, original_breeds=[1827]),
            ):
                self.assertEqual(
                    native_dungeon_achievements.settle(
                        db, self.store, self.character, event, fight=self.fight
                    ),
                    [],
                )
            record.assert_not_called()
