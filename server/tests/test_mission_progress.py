import copy
import unittest
from unittest.mock import patch

from wakfu_server.achievements import (
    conversation,
    mission_progress,
    mission_toolkit_planner,
    native_effective_eligibility,
)


class MissionProgressTests(unittest.TestCase):
    def setUp(self):
        self.definition = {
            "d": 91,
            "native_class": "aJM",
            "aqb": False,
            "cjI": {"always": True},
            "cjJ": [
                {"d": 901, "ckc": {"always": True}, "cke": {"always": True}},
                {"d": 902, "ckc": {"always": True}, "cke": {"always": True}},
            ],
            "cjK": [{"d": 77}],
        }
        self.character = {"id": 5, "account_id": 6}
        self.state = {
            "variables": {},
            "objectives": [],
            "running": [91],
            "completed": [],
            "tracking": [91],
            "recent": [],
            "completion_dates": {},
        }
        self.criteria = patch(
            "wakfu_server.dungeon_criteria.evaluate", return_value=True
        )
        self.criteria.start()
        self.addCleanup(self.criteria.stop)

    def test_two_objectives_complete_once_and_replay_is_idempotent(self):
        first, rewards, added, completed = mission_progress.advance_objective(
            self.state,
            self.definition,
            901,
            character=self.character,
            store=object(),
            now_ms=100,
        )
        self.assertEqual(
            ([901], [], [901], []), (first["objectives"], rewards, added, completed)
        )
        second, rewards, added, completed = mission_progress.advance_objective(
            first,
            self.definition,
            902,
            character=self.character,
            store=object(),
            now_ms=200,
        )
        self.assertEqual([901, 902], second["objectives"])
        self.assertEqual(([(91, {"d": 77})], [902], [91]), (rewards, added, completed))
        self.assertEqual([], second["running"])
        self.assertEqual([91], second["completed"])
        self.assertEqual({"91": 200}, second["completion_dates"])
        replay = mission_progress.advance_objective(
            second,
            self.definition,
            902,
            character=self.character,
            store=object(),
            now_ms=300,
        )
        self.assertEqual((second, [], [], []), replay)

    def test_criteria_failure_and_inactive_quest_do_not_advance(self):
        with patch("wakfu_server.dungeon_criteria.evaluate", return_value=False):
            with self.assertRaisesRegex(ValueError, "prerequisite"):
                mission_progress.advance_objective(
                    self.state,
                    self.definition,
                    901,
                    character=self.character,
                    store=object(),
                    now_ms=100,
                )
        inactive = copy.deepcopy(self.state)
        inactive["running"] = []
        with self.assertRaisesRegex(ValueError, "not running"):
            mission_progress.advance_objective(
                inactive,
                self.definition,
                901,
                character=self.character,
                store=object(),
                now_ms=100,
            )

    def test_conversation_adapter_preserves_qualified_fact_checks(self):
        fact = {
            "kind": "qualified_native_quest_conversation_v1",
            "character_id": 5,
            "account_id": 6,
            "quest_id": 91,
            "objective_id": 901,
            "native_definition_sha256": conversation._digest(self.definition),
        }
        with patch.object(
            mission_progress,
            "advance_objective",
            return_value=(self.state, [], [901], []),
        ) as transition:
            result = conversation.advance(
                self.state,
                fact,
                self.definition,
                character=self.character,
                store=object(),
                now_ms=100,
            )
        self.assertEqual((self.state, [], [901], []), result)
        self.assertEqual(901, transition.call_args.args[2])
        fact["account_id"] = 999
        with self.assertRaisesRegex(ValueError, "Invalid native conversation"):
            conversation.advance(
                self.state,
                fact,
                self.definition,
                character=self.character,
                store=object(),
                now_ms=100,
            )


class BrakmarPlatformProgressTests(unittest.TestCase):
    def test_platform_c_requires_platforms_a_and_b_and_the_earned_office_report(self):
        objective = {
            "d": 6067,
            "ckc": "IsAchievementObjectiveComplete(6197) && !IsAchievementObjectiveComplete(6064)",
            "cke": (
                "IsAchievementObjectiveComplete(6065) && IsAchievementObjectiveComplete(6066)"
                " && IsAchievementObjectiveComplete(6067)"
            ),
        }
        definition = {
            "d": 2927,
            "native_class": "aJM",
            "aqb": False,
            "cjI": "IsAchievementComplete(2771)",
            "cjJ": [objective, {"d": 6064}],
            "cjK": [],
        }
        state = dict(
            variables={},
            running=[2927],
            completed=[2771],
            tracking=[2927],
            recent=[],
            completion_dates={},
        )
        context = dict(character={"id": 5, "account_id": 6}, store=None, now_ms=100)
        with patch.object(
            native_effective_eligibility,
            "_BRAKMAR_PLATFORM_DEFINITION",
            conversation._digest(definition),
        ):
            for flags in (
                [6065, 6066],
                [6197, 6065],
                [6197, 6066],
                [6197, 6065, 6066, 6064],
            ):
                with self.subTest(flags=flags):
                    before = dict(state, objectives=flags)
                    self.assertFalse(
                        mission_toolkit_planner._eligible(
                            before, definition, objective, **context
                        )
                    )
                    with self.assertRaises(
                        mission_progress.ObjectivePrerequisiteUnavailable
                    ):
                        mission_progress.advance_objective(
                            before, definition, 6067, **context
                        )
            before = dict(state, objectives=[6197, 6065, 6066])
            self.assertTrue(
                mission_toolkit_planner._eligible(
                    before, definition, objective, **context
                )
            )
            after, _, added, completed = mission_progress.advance_objective(
                before, definition, 6067, **context
            )
            self.assertEqual([6067], added)
            self.assertEqual([], completed)
            self.assertIn(6067, after["objectives"])
            self.assertNotIn(6067, before["objectives"])

            changed = dict(objective, cke="")
            corrupted = dict(definition, cjJ=[changed, {"d": 6064}])
            self.assertFalse(
                mission_toolkit_planner._eligible(
                    before, definition, changed, **context
                )
            )
            self.assertFalse(
                mission_toolkit_planner._eligible(before, corrupted, changed, **context)
            )
            with self.assertRaisesRegex(ValueError, "Unqualified Brakmar platform"):
                mission_progress.advance_objective(before, corrupted, 6067, **context)

            other_quest = dict(definition, d=9001)
            self.assertFalse(
                mission_toolkit_planner._eligible(
                    before, other_quest, objective, **context
                )
            )


class SufokiaTunnelProgressTests(unittest.TestCase):
    def test_tunnel_completion_keeps_the_earned_temple_victory_guard(self):
        objective = {
            "d": 6313,
            "ckc": "IsAchievementObjectiveComplete(6106)",
            "cke": "IsAchievementObjectiveComplete(6313)",
        }
        definition = {
            "d": 2930,
            "native_class": "aJM",
            "aqb": False,
            "cjI": "IsAchievementComplete(2929)",
            "cjJ": [objective],
            "cjK": [],
        }
        state = dict(
            variables={},
            running=[2930],
            completed=[2929],
            objectives=[],
            tracking=[2930],
            recent=[],
            completion_dates={},
        )
        context = dict(character={"id": 5, "account_id": 6}, store=None, now_ms=100)
        with patch.object(
            native_effective_eligibility,
            "_SUFOKIA_TUNNEL_DEFINITION",
            conversation._digest(definition),
        ):
            with self.assertRaises(mission_progress.ObjectivePrerequisiteUnavailable):
                mission_progress.advance_objective(state, definition, 6313, **context)
            before = dict(state, objectives=[6106])
            after, _, added, completed = mission_progress.advance_objective(
                before, definition, 6313, **context
            )
            self.assertEqual(([6313], [2930]), (added, completed))
            self.assertEqual(
                (after, [], [], []),
                mission_progress.advance_objective(after, definition, 6313, **context),
            )
            altered = dict(definition, cjJ=[dict(objective, cke="")])
            with self.assertRaisesRegex(ValueError, "Unqualified Sufokia tunnel"):
                mission_progress.advance_objective(before, altered, 6313, **context)


if __name__ == "__main__":
    unittest.main()
