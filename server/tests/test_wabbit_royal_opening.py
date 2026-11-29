"""Wabbit royal entry uses the existing Lenald and an exact committed portal."""

import json
from copy import deepcopy
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import quest_npc
from wakfu_server.achievements import mission_toolkit_planner


ROOT = Path(quest_npc.__file__).resolve().parents[1]
CHARACTER = {"id": 1, "account_id": 1, "level": 120, "map_id": 1393, "instance_id": 0}


class WabbitRoyalOpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.document = json.loads(
            (ROOT / "maps/native_quest_conversation_contracts.json").read_text()
        )

    def state(self, *, running, objectives):
        return {
            "running": running,
            "objectives": objectives,
            "completed": [],
            "active": [],
            "active_periods": {},
            "active_unknown": [],
            "completion_dates": {},
            "timed": {},
            "variables": {},
            "tracking": [],
            "recent": [],
        }

    def test_lenald_switches_to_the_royal_reply_for_only_its_pending_stage(self):
        lenald = next(
            item
            for item in self.document["placements"]
            if item["row"]["reference_id"] == 2613
        )
        with self.subTest("royal and Harebourg both active"):
            for objectives, expected in (
                ([], 2174),
                ([10638], 5860),
                ([10638, 10639], 2174),
            ):
                state = self.state(running=[1418, 5167], objectives=objectives)
                self.assertEqual(
                    quest_npc._running_root(None, CHARACTER, lenald, state), expected
                )
        self.assertIn([5860, 13451, 0], lenald["graph"])
        self.assertIn([2213, 5303, 0], lenald["graph"])

    def test_exact_secret_entry_requires_the_prison_objective(self):
        profile = json.loads(
            (
                ROOT / "achievements/mission_profiles/wabbit-royal-secret-passage.json"
            ).read_text()
        )
        definitions = [row for row in self.document["definitions"] if row["d"] == 5167]
        for objectives, reference, map_id, expected in (
            ([10638, 10639], 4641, 1393, []),
            ([10638, 10639, 10640], 4647, 1393, []),
            ([10638, 10639, 10640], 4641, 1384, []),
            ([10638, 10639, 10640], 4641, 1393, [5167]),
        ):
            with self.subTest(objectives=objectives, endpoint=reference, map_id=map_id):
                _, _, added, completed = mission_toolkit_planner.plan(
                    self.state(running=[5167], objectives=objectives),
                    definitions,
                    profile,
                    dict(
                        kind="transport_entered",
                        reference=reference,
                        quantity=1,
                    ),
                    character={**CHARACTER, "map_id": map_id},
                    store=None,
                    now_ms=1,
                )
                self.assertEqual(completed, expected)
                self.assertEqual(10822 in added, bool(expected))

    def test_shared_menu_requires_reviewed_stage_and_exact_concurrent_quests(self):
        lenald = deepcopy(
            next(
                item
                for item in self.document["placements"]
                if item["row"]["reference_id"] == 2613
            )
        )
        lenald["running_roots"]["5176"] = 5821
        lenald["shared_running_menus"] = [
            {
                "root": 5820,
                "choices": {"1418": 13467, "5176": 13397},
                "criterion": "IsAchievementObjectiveComplete(10738)",
                "evidence": "Both branches have independently gated native choices.",
            }
        ]
        for running, expected in (([1418], 2174), ([5176], 5821), ([1418, 5176], 5820)):
            with self.subTest(running=running):
                self.assertEqual(
                    quest_npc._running_root(
                        None,
                        CHARACTER,
                        lenald,
                        self.state(running=running, objectives=[10738]),
                    ),
                    expected,
                )
        for running, objectives in (([1418, 5176], []), ([1418, 5167, 5176], [10738])):
            with self.subTest(running=running, objectives=objectives):
                with self.assertRaisesRegex(
                    ValueError, "Conflicting active quest chain"
                ):
                    quest_npc._running_root(
                        None,
                        CHARACTER,
                        lenald,
                        self.state(running=running, objectives=objectives),
                    )

    def test_personal_offer_uses_owner_journal_and_matching_notification(self):
        owner = {**CHARACTER, "map_id": 1384}
        offer = {
            "criterion": "IsAchievementRunning(5178) and not IsAchievementObjectiveComplete(10810)",
            "refresh_on": [5178, 10810],
        }
        db = Mock()
        db.execute.return_value.fetchone.return_value = {
            "snapshot": {"running": [5178], "completed": [], "objectives": []}
        }
        self.assertTrue(quest_npc.personal_offer_visible(db, Mock(), owner, offer))
        self.assertFalse(quest_npc.personal_offer_visible(db, Mock(), None, offer))
        db.execute.return_value.fetchone.return_value["snapshot"]["objectives"] = [
            10810
        ]
        self.assertFalse(quest_npc.personal_offer_visible(db, Mock(), owner, offer))
        source = {
            "placements": [
                {"row": {"actor_id": -1, "map_id": 1384}, "personal_offer": offer},
            ]
        }
        with patch.object(quest_npc, "_reviewed_source", return_value=source):
            own_notification = (13312, struct.pack(">qi", owner["id"], 5178))
            other_notification = (13312, struct.pack(">qi", owner["id"] + 1, 5178))
            self.assertEqual(
                quest_npc.changed_personal_offers(owner, [own_notification]), {-1}
            )
            self.assertFalse(
                quest_npc.changed_personal_offers(owner, [other_notification])
            )
            self.assertFalse(
                quest_npc.changed_personal_offers(
                    {**owner, "instance_id": 1}, [own_notification]
                )
            )

    def test_dojo_uses_the_walkable_east_approach(self):
        dojo = next(
            item
            for item in self.document["placements"]
            if item["row"]["actor_id"] == -2251799957105536
        )
        self.assertEqual(dojo["interaction_anchor"], {"x": -54, "y": -50, "z": 6})
        owner = {**CHARACTER, "map_id": 1384, "x": -54, "y": -50, "z": 6}
        self.assertTrue(quest_npc._nearby_placement(owner, dojo["row"], dojo))
        self.assertFalse(
            quest_npc._nearby_placement({**owner, "x": -56}, dojo["row"], dojo)
        )
