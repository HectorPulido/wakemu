from copy import deepcopy
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import (
    mission_dependencies,
    native_dungeon_achievements,
    shadofang_achievements as shadofang,
    storage,
)


class ShadofangAchievementsTest(unittest.TestCase):
    boss_id = -123
    character = dict(id=385, account_id=311, map_id=1229, instance_id=135, level=241)
    event = dict(
        fight_id=1000,
        completed_dungeon_id=135,
        original_breeds=[4770],
        original_monsters=[[-123, 4770]],
    )
    store = SimpleNamespace(
        clock=lambda: 1,
        now=lambda: datetime.fromtimestamp(1, timezone.utc),
    )
    final = dict(
        rooms=[
            dict(
                monsters=[
                    dict(
                        ref_id=4770, count=1, role="boss", min_level=200, max_level=200
                    )
                ]
            )
        ]
    )

    def state(self):
        return dict(
            variables={},
            objectives=[],
            running=[],
            completed=[2192],
            tracking=[],
            recent=[],
            completion_dates={},
        )

    def state_applied(self, uid, ref, level):
        return dict(
            kind="state_applied",
            actor_id=self.boss_id,
            uid=uid,
            state_id=ref,
            level=level,
            instant=False,
        )

    def fight(self, *events):
        return SimpleNamespace(
            id=self.event["fight_id"],
            phase="finished",
            winner=0,
            actors={
                385: SimpleNamespace(id=385, team=0, controlled=True, hp=100),
                382: SimpleNamespace(id=382, team=0, controlled=True, hp=100),
            },
            events=list(events),
        )

    def test_facts_use_pre_death_state_and_reject_any_prior_player_ko(self):
        fixture = self.fight(
            self.state_applied(10, 5712, 3),
            self.state_applied(11, 5722, 5),
            dict(kind="death", actor_id=382),
            dict(kind="resurrection", actor_id=382),
            dict(kind="death", actor_id=self.boss_id),
            dict(kind="state_removed", actor_id=self.boss_id, uid=10),
            dict(kind="state_removed", actor_id=self.boss_id, uid=11),
        )
        self.assertEqual(
            shadofang._combat_facts(fixture, self.boss_id),
            dict(no_ko=False, fusion=3, ultimate=5),
        )
        fixture.events.insert(
            2, dict(kind="state_removed", actor_id=self.boss_id, uid=10)
        )
        self.assertEqual(
            shadofang._combat_facts(fixture, self.boss_id),
            dict(no_ko=False, fusion=0, ultimate=5),
        )
        self.assertIsNone(shadofang._combat_facts(self.fight(), self.boss_id))

    def test_six_real_windows_finish_exact_challenges_and_aggregate(self):
        _, definitions = shadofang.source()
        state, earned = self.state(), []
        for win in range(1, 8):
            facts = dict(
                no_ko=win == 2,
                fusion=3 if win == 3 else 0,
                ultimate=5 if win == 4 else 0,
            )
            state, claims, _, _ = shadofang._advance(
                state,
                self.event,
                definitions,
                facts,
                character=self.character,
                store=self.store,
                now_ms=win,
            )
            earned.extend(claims)
            self.assertEqual(state["variables"], {"696": win})
            self.assertEqual(4259 in state["completed"], True)
            self.assertEqual(4261 in state["completed"], win >= 4)
            self.assertEqual(4260 in state["completed"], win >= 6)
            self.assertEqual(4262 in state["completed"], win >= 6)
        self.assertEqual(
            state["objectives"], [8796, 8797, 8798, 8799, 8800, 8865, 8866, 8877]
        )
        self.assertCountEqual(
            [(identity, reward["d"]) for identity, reward in earned],
            [
                (4259, 7993),
                (4259, 7994),
                (4260, 7995),
                (4260, 7996),
                (4261, 7997),
                (4262, 7998),
                (4262, 8027),
            ],
        )

    def test_owned_final_replays_only_once_and_rejects_unattributed_admin(self):
        _, definitions = shadofang.source()
        db = Mock()
        db.execute.return_value.fetchone.return_value = self.final
        db.execute.return_value.fetchall.return_value = [
            dict(definition_id=identity, data={"native": row})
            for identity, row in definitions.items()
        ]
        fight = self.fight(
            self.state_applied(10, 5712, 3),
            self.state_applied(11, 5722, 5),
            dict(kind="death", actor_id=self.boss_id),
        )
        with (
            patch.object(
                storage, "load_locked", side_effect=lambda *_: deepcopy(self.state())
            ),
            patch.object(storage, "record_event", side_effect=[True, False]) as record,
            patch.object(
                mission_dependencies, "settle", return_value={"packets": ["paid"]}
            ) as paid,
        ):
            for expected in (["paid"], []):
                self.assertEqual(
                    native_dungeon_achievements.settle(
                        db, self.store, self.character, self.event, fight=fight
                    ),
                    expected,
                )
            fight.events.append(
                dict(kind="administrative_outcome", command="!winfight")
            )
            self.assertEqual(
                native_dungeon_achievements.settle(
                    db, self.store, self.character, self.event, fight=fight
                ),
                [],
            )
        self.assertEqual(record.call_count, 2)
        self.assertEqual(record.call_args.args[2], "native-shadofang-victory:1000")
        self.assertEqual(
            record.call_args.args[3],
            {
                "dungeon_id": 135,
                "fight_id": 1000,
                "no_ko": True,
                "fusion": 3,
                "ultimate": 5,
            },
        )
        self.assertEqual(
            db.execute.call_args_list[0].args[1],
            (1000, 135, 385, "native_dungeon_135", 135, 138, 1229, 1233, 30692, 3674),
        )
        paid.assert_called_once()

    def test_authenticated_winfight_earns_victory_using_retained_strategy_facts(self):
        _, definitions = shadofang.source()
        db = Mock()
        db.execute.return_value.fetchone.return_value = self.final
        db.execute.return_value.fetchall.return_value = [
            dict(definition_id=identity, data={"native": row})
            for identity, row in definitions.items()
        ]
        fight = self.fight(
            self.state_applied(10, 5712, 3),
            self.state_applied(11, 5722, 5),
            dict(kind="state_removed", actor_id=self.boss_id, uid=11),
            dict(
                kind="administrative_outcome",
                command="!winfight",
                account_id=self.character["account_id"],
                character_id=self.character["id"],
                winner=0,
            ),
            dict(kind="finished", winner=0),
        )
        fight.phase = "finished"
        fight.actors[385].owner_id = self.character["account_id"]
        fight.actors[self.boss_id] = SimpleNamespace(
            id=self.boss_id, team=1, controlled=False, hp=0
        )
        with (
            patch.object(storage, "load_locked", return_value=self.state()),
            patch.object(storage, "record_event", side_effect=[True, False]) as record,
            patch.object(
                mission_dependencies, "settle", return_value={"packets": ["paid"]}
            ) as paid,
        ):
            for expected in (["paid"], []):
                self.assertEqual(
                    native_dungeon_achievements.settle(
                        db, self.store, self.character, self.event, fight=fight
                    ),
                    expected,
                )
        facts = record.call_args.args[3]
        self.assertEqual(
            facts,
            dict(dungeon_id=135, fight_id=1000, no_ko=True, fusion=3, ultimate=0),
        )
        after, _, objectives, _ = paid.call_args.args[4]
        self.assertEqual(after["variables"]["696"], 1)
        self.assertIn(8865, objectives)
        self.assertIn(8866, objectives)
        self.assertNotIn(8877, objectives)
        paid.assert_called_once()
