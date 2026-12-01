"""Focused native combat mission transitions for bosses, dungeons and mobs."""
import copy
import json
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server.achievements import (
    combat_mission_activation,
    combat_missions,
    service,
)


def definition(quest_id, objective_ids, *, rewards=()):
    return {
        "d": quest_id,
        "native_class": "aJM",
        "aqb": False,
        "cjI": "",
        "cjP": 1,
        "cjL": 0,
        "cjU": 0,
        "getDuration": 0,
        "cjJ": [
            {"d": objective_id, "ckc": {"always": True}, "cke": {"always": True}}
            for objective_id in objective_ids
        ],
        "cjK": [{"d": reward_id} for reward_id in rewards],
    }


def ruel_category_mixed_mission_data():
    ruel = definition(4002, [8487])
    ruel["cjG"] = 681
    sibling = definition(5000, [9001])
    return (
        [
            {
                "quest_id": 4002,
                "objective_id": 8487,
                "kind": "monster",
                "target_id": 2630,
                "count": 1,
                "acceptance": "explicit",
                "evidence": "Native category 681 Ruel hunt.",
            },
            {
                "quest_id": 5000,
                "objective_id": 9001,
                "kind": "monster",
                "target_id": 2630,
                "count": 1,
                "evidence": "Unrelated generic sibling mission.",
            },
        ],
        {4002: ruel, 5000: sibling},
    )


class _Cursor:
    def __init__(self, rows=()):
        self.rows = list(rows) if isinstance(rows, (list, tuple)) else [rows]

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return self.rows


class _CombatMissionReceiptDB:
    def __init__(self, publication=None, definitions=None, receipt=None):
        self.publication = publication
        self.definitions = definitions or {}
        self.receipt = receipt
        self.inserted_payload = None
        self.receipt_completed = False

    def execute(self, query, params=()):
        if "SELECT value FROM settings" in query:
            return _Cursor(
                None if self.publication is None else {"value": self.publication}
            )
        if "FROM native_quest_metadata_definitions" in query:
            _, identities = params
            return _Cursor(
                [
                    {
                        "definition_id": identity,
                        "data": {"native": self.definitions[identity]},
                    }
                    for identity in identities
                    if identity in self.definitions
                ]
            )
        if query.startswith("INSERT INTO character_combat_mission_counts"):
            return _Cursor()
        if query.startswith("INSERT INTO character_combat_mission_receipts"):
            self.inserted_payload = params[2].obj
            self.receipt = {
                "payload": self.inserted_payload,
                "completed_at": None,
            }
            return _Cursor({"fight_id": params[1]})
        if query.startswith("SELECT payload,completed_at"):
            return _Cursor(self.receipt)
        if query.startswith("SELECT objective_id,count"):
            return _Cursor([])
        if query.startswith("UPDATE character_combat_mission_receipts"):
            self.receipt_completed = True
            return _Cursor()
        raise AssertionError(f"Unexpected combat mission SQL: {query}")


class CombatMissionTransitionTests(unittest.TestCase):
    def setUp(self):
        self.definitions = {
            10: definition(10, [101], rewards=[501]),  # one boss kill
            20: definition(20, [201], rewards=[502]),  # completed dungeon
            30: definition(30, [301], rewards=[503]),  # two matching monsters
            40: definition(40, [401]),  # second objective gates final reward
            50: definition(50, [501], rewards=[504]),  # boss in its required dungeon
        }
        self.rules = [
            {
                "quest_id": 10,
                "objective_id": 101,
                "kind": "monster",
                "target_id": 700,
                "count": 1,
                "evidence": "boss quest",
            },
            {
                "quest_id": 20,
                "objective_id": 201,
                "kind": "dungeon",
                "target_id": 88,
                "count": 1,
                "evidence": "dungeon quest",
            },
            {
                "quest_id": 30,
                "objective_id": 301,
                "kind": "monster",
                "target_id": 701,
                "count": 2,
                "evidence": "monster quest",
            },
            {
                "quest_id": 40,
                "objective_id": 401,
                "kind": "monster",
                "target_id": 700,
                "count": 1,
                "evidence": "active only",
            },
            {
                "quest_id": 50,
                "objective_id": 501,
                "kind": "boss",
                "target_id": 800,
                "dungeon_id": 88,
                "count": 1,
                "evidence": "boss in final dungeon",
            },
        ]
        self.state = {
            "variables": {},
            "objectives": [],
            "running": [10, 20, 30, 40, 50],
            "completed": [],
            "tracking": [10, 20, 30, 40, 50],
            "recent": [],
            "completion_dates": {},
        }
        self.character = {"id": 5, "account_id": 6, "level": 100}

    def advance(self, state, event, counts=None, *, criteria=True):
        with patch("wakfu_server.dungeon_criteria.evaluate", return_value=criteria):
            return combat_missions.advance(
                state,
                event,
                self.rules,
                self.definitions,
                character=self.character,
                store=object(),
                now_ms=1234,
                counts={} if counts is None else counts,
            )

    def test_boss_kill_and_multi_monster_threshold_progress_only_matching_active_quests(
        self,
    ):
        updated, intents, objectives, completed, counts = self.advance(
            self.state,
            {
                "fight_id": 1,
                "original_breeds": [700, 701, 701],
                "completed_dungeon_id": None,
            },
        )
        self.assertEqual([101, 301, 401], objectives)
        self.assertEqual([10, 30, 40], completed)
        self.assertEqual([(10, {"d": 501}), (30, {"d": 503})], intents)
        self.assertEqual([101, 301, 401], updated["objectives"])
        self.assertEqual({101: 1, 301: 2, 401: 1}, counts)
        self.assertNotIn(30, updated["running"])

    def test_dungeon_completion_matches_definition_and_native_criteria(self):
        updated, intents, objectives, completed, counts = self.advance(
            self.state,
            {"fight_id": 2, "original_breeds": [], "completed_dungeon_id": 88},
        )
        self.assertEqual(
            ([201], [20], [(20, {"d": 502})]), (objectives, completed, intents)
        )
        self.assertEqual({201: 1}, counts)
        self.assertNotIn(20, updated["running"])

        blocked, intents, objectives, completed, counts = self.advance(
            self.state,
            {"fight_id": 3, "original_breeds": [], "completed_dungeon_id": 88},
            criteria=False,
        )
        self.assertEqual(self.state, blocked)
        self.assertEqual(([], [], [], {}), (intents, objectives, completed, counts))

    def test_monster_threshold_accumulates_across_fights_then_replay_cannot_repeat_reward(
        self,
    ):
        first, intents, objectives, completed, counts = self.advance(
            self.state,
            {"fight_id": 8, "original_breeds": [701], "completed_dungeon_id": None},
        )
        self.assertEqual(
            ([], [], [], {301: 1}), (intents, objectives, completed, counts)
        )
        second, intents, objectives, completed, counts = self.advance(
            first,
            {"fight_id": 9, "original_breeds": [701], "completed_dungeon_id": None},
            counts,
        )
        self.assertEqual(
            ([301], [30], [(30, {"d": 503})]), (objectives, completed, intents)
        )
        replay, intents, objectives, completed, replay_counts = self.advance(
            second,
            {"fight_id": 9, "original_breeds": [701], "completed_dungeon_id": None},
            counts,
        )
        self.assertEqual(
            (second, [], [], [], counts),
            (replay, intents, objectives, completed, replay_counts),
        )

    def test_boss_requires_both_breed_and_completed_dungeon(self):
        self.rules = [
            {
                "quest_id": 10,
                "objective_id": 101,
                "kind": "boss",
                "target_id": 700,
                "dungeon_id": 88,
                "count": 1,
                "evidence": "boss",
            }
        ]
        for event in (
            {"original_breeds": [700], "completed_dungeon_id": None},
            {"original_breeds": [700], "completed_dungeon_id": 89},
            {"original_breeds": [701], "completed_dungeon_id": 88},
        ):
            updated, intents, objectives, completed, counts = self.advance(
                self.state, event
            )
            self.assertEqual(
                (self.state, [], [], [], {}),
                (updated, intents, objectives, completed, counts),
            )
        updated, intents, objectives, completed, counts = self.advance(
            self.state, {"original_breeds": [700], "completed_dungeon_id": 88}
        )
        self.assertEqual(([101], [10]), (objectives, completed))

    def test_published_sewer_boss_contract_uses_real_event_rank_rewards_and_replay(
        self,
    ):
        # Isolated settlement fixture: no gameplay, live DB or quest mutation.
        # The native definition and reviewed binding are the actual shipped data.
        root = Path(__file__).resolve().parents[1] / "wakfu_server"
        native = next(
            row
            for row in json.loads(
                (root / "maps/native_mercenary_board_contracts.json").read_text()
            )["definitions"]
            if row["d"] == 2139
        )
        binding = next(
            row
            for row in json.loads(
                (
                    root
                    / "achievements/combat_mission_profiles/one-shot-native-targets.json"
                ).read_text()
            )["bindings"]
            if row["quest_id"] == 2139
        )
        self.assertEqual(
            (4231, "boss", 2157, 65),
            (
                binding["objective_id"],
                binding["kind"],
                binding["target_id"],
                binding["dungeon_id"],
            ),
        )
        rules = combat_missions.validate(
            {"schema": combat_missions.SETTING, "bindings": [binding]},
            {2139: native},
        )
        character = dict(id=5, account_id=6, level=6, effective_level=6)
        initial = dict(
            variables={},
            objectives=[],
            running=[2139],
            completed=[2147, 2149, 2150, 2151],
            tracking=[2139],
            recent=[],
            completion_dates={},
        )

        class EventDB:
            def __init__(self, dungeon_id):
                self.rows = iter(
                    [
                        dict(team=0, status="finished", fight_kind="pve"),
                        None if dungeon_id is None else dict(definition_id=dungeon_id),
                    ]
                )

            def execute(self, _sql, _args):
                return SimpleNamespace(fetchone=lambda: next(self.rows))

        def advance(breed, dungeon_id, state=initial, counts=None):
            fight = SimpleNamespace(
                id=90,
                phase="finished",
                winner=0,
                actors={
                    5: SimpleNamespace(controlled=True, owner_id=6, team=0),
                    -7: SimpleNamespace(controlled=False, team=1, hp=0),
                },
            )
            event = service._event(
                EventDB(dungeon_id), character, fight, [dict(id=-7, ref=breed)]
            )
            return combat_missions.advance(
                state,
                event,
                rules,
                {2139: native},
                character=character,
                store=None,
                now_ms=1234,
                counts={} if counts is None else counts,
            )

        unchanged = copy.deepcopy(initial)
        for breed, dungeon_id in ((2157, None), (2157, 88), (123, 65)):
            with self.subTest(breed=breed, dungeon_id=dungeon_id):
                self.assertEqual((initial, [], [], [], {}), advance(breed, dungeon_id))
        blocked = {**initial, "completed": [2147, 2149, 2150]}
        self.assertEqual((blocked, [], [], [], {}), advance(2157, 65, blocked))
        after, intents, objectives, completed, counts = advance(2157, 65)
        self.assertEqual(([4231], [2139], {4231: 1}), (objectives, completed, counts))
        self.assertEqual([(2139, reward) for reward in native["cjK"]], intents)
        self.assertEqual([3699, 4663, 7197], [reward["d"] for _, reward in intents])
        self.assertEqual((after, [], [], [], counts), advance(2157, 65, after, counts))
        self.assertEqual(unchanged, initial)

    def test_nonmatching_dungeon_and_inactive_mission_do_not_advance(self):
        inactive = copy.deepcopy(self.state)
        inactive["running"].remove(20)
        updated, intents, objectives, completed, counts = self.advance(
            inactive,
            {"fight_id": 4, "original_breeds": [702], "completed_dungeon_id": 999},
        )
        self.assertEqual(inactive, updated)
        self.assertEqual(([], [], [], {}), (intents, objectives, completed, counts))

    def test_mission_reward_waits_for_final_native_objective(self):
        definition_with_two = definition(10, [101, 102], rewards=[501])
        self.definitions[10] = definition_with_two
        self.rules.append(
            {
                "quest_id": 10,
                "objective_id": 102,
                "kind": "dungeon",
                "target_id": 88,
                "count": 1,
                "evidence": "second objective",
            }
        )
        partial, intents, objectives, completed, counts = self.advance(
            self.state,
            {"fight_id": 5, "original_breeds": [700], "completed_dungeon_id": None},
        )
        self.assertEqual([101, 401], objectives)
        self.assertEqual([], intents)
        self.assertEqual([40], completed)
        done, intents, objectives, completed, counts = self.advance(
            partial,
            {"fight_id": 6, "original_breeds": [], "completed_dungeon_id": 88},
            counts,
        )
        self.assertEqual(
            ([201, 102], [20, 10], [(20, {"d": 502}), (10, {"d": 501})]),
            (objectives, completed, intents),
        )
        self.assertEqual([101, 102, 201, 401], done["objectives"])

    def test_matching_boss_auto_accepts_once_and_native_level_condition_gates_it(self):
        definition = self.definitions[10]
        definition.update(cjP=100, cjL=0, cjU=0)
        empty = copy.deepcopy(self.state)
        empty["running"] = []
        empty["tracking"] = []
        event = {"fight_id": 7, "original_breeds": [700], "completed_dungeon_id": None}
        with patch("wakfu_server.dungeon_criteria.evaluate", return_value=True):
            accepted, started = combat_mission_activation.auto_accept(
                empty,
                event,
                [self.rules[0]],
                self.definitions,
                character=self.character,
                store=object(),
                now_ms=1000,
            )
            replay, replay_started = combat_mission_activation.auto_accept(
                accepted,
                event,
                [self.rules[0]],
                self.definitions,
                character=self.character,
                store=object(),
                now_ms=2000,
            )
            under_level, blocked = combat_mission_activation.auto_accept(
                empty,
                event,
                [self.rules[0]],
                self.definitions,
                character={**self.character, "level": 99},
                store=object(),
                now_ms=3000,
            )
        self.assertEqual(([10], [10]), (started, accepted["running"]))
        self.assertIn(10, accepted["tracking"])
        self.assertEqual(([], accepted), (replay_started, replay))
        self.assertEqual(([], empty), (blocked, under_level))

    def test_boss_binding_requires_both_original_breed_and_completed_dungeon(self):
        self.definitions[50].update(cjP=1, cjL=0, cjU=0)
        rule = self.rules[-1]
        wrong_dungeon = {
            "fight_id": 10,
            "original_breeds": [800],
            "completed_dungeon_id": 99,
        }
        accepted, started = combat_mission_activation.auto_accept(
            {**copy.deepcopy(self.state), "running": [], "tracking": []},
            wrong_dungeon,
            [rule],
            self.definitions,
            character=self.character,
            store=object(),
            now_ms=1000,
        )
        self.assertEqual([], started)
        self.assertNotIn(50, accepted["running"])

        correct = {**wrong_dungeon, "completed_dungeon_id": 88}
        with patch("wakfu_server.dungeon_criteria.evaluate", return_value=True):
            accepted, started = combat_mission_activation.auto_accept(
                {**copy.deepcopy(self.state), "running": [], "tracking": []},
                correct,
                [rule],
                self.definitions,
                character=self.character,
                store=object(),
                now_ms=1000,
            )
        self.assertEqual([50], started)
        updated, intents, objectives, completed, counts = self.advance(
            accepted, correct
        )
        self.assertEqual(
            ([501], [50], [(50, {"d": 504})]), (objectives, completed, intents)
        )

    def test_native_story_level_victory_uses_real_level_and_only_the_bound_objective(
        self,
    ):
        native = {
            "d": 2692,
            "native_class": "aJM",
            "aqb": False,
            "cjI": "IsAchievementComplete(2691)",
            "cjP": 20,
            "cjL": 0,
            "cjU": 0,
            "getDuration": 0,
            "cjJ": [
                {"d": 5312, "ckc": "", "cke": "", "ckf": []},
                {"d": 5313, "ckc": "", "cke": "", "ckf": []},
            ],
            "cjK": [{"d": 6001}],
        }
        rule = {
            "quest_id": 2692,
            "objective_id": 5312,
            "kind": "victory",
            "minimum_level": 20,
            "count": 1,
            "acceptance": "explicit",
            "evidence": "Native objective5312: reach level20 and win a fight.",
        }
        rules = combat_missions.validate(
            {"schema": combat_missions.SETTING, "bindings": [rule]},
            {2692: native},
        )
        state = {
            "variables": {},
            "objectives": [],
            "running": [2692],
            "completed": [],
            "tracking": [2692],
            "recent": [],
            "completion_dates": {},
        }
        event = {
            "fight_id": 90,
            "original_breeds": [271],
            "completed_dungeon_id": None,
        }

        with patch("wakfu_server.dungeon_criteria.evaluate", return_value=True):
            under_level = combat_missions.advance(
                state,
                event,
                rules,
                {2692: native},
                character={"id": 5, "level": 19},
                store=object(),
                now_ms=1234,
                counts={},
            )
            qualified = combat_missions.advance(
                state,
                event,
                rules,
                {2692: native},
                character={"id": 5, "level": 20},
                store=object(),
                now_ms=1234,
                counts={},
            )

        self.assertEqual((state, [], [], [], {}), under_level)
        after, rewards, objectives, completed, counts = qualified
        self.assertEqual([5312], objectives)
        self.assertEqual([], completed)
        self.assertEqual([], rewards)
        self.assertEqual({5312: 1}, counts)
        self.assertIn(5312, after["objectives"])
        self.assertNotIn(5313, after["objectives"])
        self.assertIn(2692, after["running"])

    def test_explicit_victory_does_not_auto_accept_and_needs_original_enemy(self):
        rule = {
            "quest_id": 2692,
            "objective_id": 5312,
            "kind": "victory",
            "minimum_level": 20,
            "count": 1,
            "acceptance": "explicit",
            "evidence": "Reviewed level-gated story victory.",
        }
        native = {
            "d": 2692,
            "native_class": "aJM",
            "aqb": False,
            "cjI": "",
            "cjP": 20,
            "cjL": 0,
            "cjU": 0,
            "getDuration": 0,
            "cjJ": [{"d": 5312, "ckc": "", "cke": "", "ckf": []}],
            "cjK": [],
        }
        empty = {
            "variables": {},
            "objectives": [],
            "running": [],
            "completed": [],
            "tracking": [],
            "recent": [],
            "completion_dates": {},
        }
        event = {"fight_id": 91, "original_breeds": [271]}
        accepted, started = combat_mission_activation.auto_accept(
            empty,
            event,
            [rule],
            {2692: native},
            character={"id": 5, "level": 20},
            store=object(),
            now_ms=1234,
        )
        self.assertEqual((empty, []), (accepted, started))
        self.assertFalse(
            combat_mission_activation._matches(rule, {"original_breeds": []})
        )

    def test_victory_binding_rejects_invalid_level_threshold_or_implicit_acceptance(
        self,
    ):
        native = {
            "d": 2692,
            "native_class": "aJM",
            "aqb": False,
            "cjI": "",
            "cjP": 20,
            "cjL": 0,
            "cjU": 0,
            "getDuration": 0,
            "cjJ": [{"d": 5312, "ckc": "", "cke": "", "ckf": []}],
            "cjK": [],
        }
        rule = {
            "quest_id": 2692,
            "objective_id": 5312,
            "kind": "victory",
            "minimum_level": 20,
            "count": 1,
            "acceptance": "explicit",
            "evidence": "Reviewed level-gated story victory.",
        }
        for invalid in (
            {**rule, "minimum_level": 19},
            {**rule, "minimum_level": True},
            {**rule, "acceptance": "on_matching_victory"},
            {key: value for key, value in rule.items() if key != "acceptance"},
            {**rule, "count": 2},
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    combat_missions.validate(
                        {"schema": combat_missions.SETTING, "bindings": [invalid]},
                        {2692: native},
                    )

    def test_native_ruel_category_is_excluded_from_same_fight_generic_start_and_settle(
        self,
    ):
        rules, definitions = ruel_category_mixed_mission_data()
        document = {
            "schema": combat_missions.SETTING,
            "revision": "a" * 64,
            "bindings": rules,
        }
        event = {
            "fight_id": 100,
            "original_breeds": [2630],
            "completed_dungeon_id": None,
        }
        db = _CombatMissionReceiptDB(publication=document, definitions=definitions)
        character = {"id": 5, "account_id": 6, "level": 150}
        initial = {
            "variables": {},
            "objectives": [],
            "running": [],
            "completed": [],
            "tracking": [],
            "recent": [],
            "completion_dates": {},
        }
        store = SimpleNamespace(now=lambda: datetime.fromtimestamp(100, timezone.utc))
        from wakfu_server.achievements import storage, wire, mission_toolkit

        with (
            patch.object(
                storage,
                "load_locked",
                side_effect=[copy.deepcopy(initial), copy.deepcopy(initial)],
            ),
            patch.object(storage, "store") as persist,
            patch.object(wire, "changes", return_value=[]),
            patch.object(mission_toolkit, "settle_completions", return_value=[]),
            patch("wakfu_server.dungeon_criteria.evaluate", return_value=True),
        ):
            self.assertTrue(combat_missions.stage(db, store, character, event))
            self.assertEqual(
                [
                    (rule["quest_id"], rule["objective_id"])
                    for rule in db.inserted_payload["rules"]
                ],
                [(5000, 9001)],
            )
            self.assertEqual(db.inserted_payload["started"], [5000])
            self.assertNotIn(4002, db.inserted_payload["definitions"])

            combat_missions.settle(db, store, character, event)

        self.assertTrue(db.receipt_completed)
        saved = persist.call_args.args[2]
        self.assertEqual(saved["completed"], [5000])
        self.assertEqual(saved["objectives"], [9001])
        self.assertNotIn(4002, saved["running"])
        self.assertNotIn(8487, saved["objectives"])

    def test_legacy_mixed_receipt_replay_drops_ruel_and_keeps_generic_sibling(self):
        rules, definitions = ruel_category_mixed_mission_data()
        event = {
            "fight_id": 101,
            "original_breeds": [2630],
            "completed_dungeon_id": None,
        }
        legacy_payload = {
            "event": event,
            "rules": rules,
            "definitions": {
                str(identity): native for identity, native in definitions.items()
            },
            "started": [4002, 5000],
            "occurred_at_ms": 2000,
        }
        db = _CombatMissionReceiptDB(
            receipt={"payload": legacy_payload, "completed_at": None}
        )
        character = {"id": 5, "account_id": 6, "level": 150}
        initial = {
            "variables": {},
            "objectives": [],
            "running": [],
            "completed": [],
            "tracking": [],
            "recent": [],
            "completion_dates": {},
        }
        store = SimpleNamespace(now=lambda: datetime.fromtimestamp(200, timezone.utc))
        from wakfu_server.achievements import storage, wire, mission_toolkit

        with (
            patch.object(storage, "load_locked", return_value=copy.deepcopy(initial)),
            patch.object(storage, "store") as persist,
            patch.object(wire, "changes", return_value=[]),
            patch.object(mission_toolkit, "settle_completions", return_value=[]),
            patch("wakfu_server.dungeon_criteria.evaluate", return_value=True),
        ):
            combat_missions.settle(db, store, character, event)

        self.assertTrue(db.receipt_completed)
        saved = persist.call_args.args[2]
        self.assertEqual(saved["completed"], [5000])
        self.assertEqual(saved["objectives"], [9001])
        self.assertNotIn(4002, saved["running"])
        self.assertNotIn(8487, saved["objectives"])


if __name__ == "__main__":
    unittest.main()
