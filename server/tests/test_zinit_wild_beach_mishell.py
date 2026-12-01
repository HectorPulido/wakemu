"""Wild Beach combat objectives retain their original sources and owner guards."""

import unittest

from wakfu_server.achievements import (
    mission_progress,
    native_effective_eligibility,
    source_quest_encounters,
)


class WildBeachMishellTests(unittest.TestCase):
    def setUp(self):
        self.document = source_quest_encounters._read_document(
            source_quest_encounters.SOURCE.with_name("zinit-wild-beach-mishell.v1.json")
        )

    def test_exact_sources_and_private_owner_guards(self):
        expected = (
            (27578, 6914, 2813, 3000, 2262, 18553, 18555, (4287, 4288)),
            (27575, 6915, 2810, 6000, 2241, 18358, 18360, (4286,)),
        )
        self.assertEqual(len(self.document["bindings"]), len(expected))
        for row, values in zip(self.document["bindings"], expected, strict=True):
            identity, objective, effect, duration, scenario, start, win, roster = values
            with self.subTest(source=identity):
                self.assertEqual(
                    (row["source"]["map_id"], row["source"]["id"]), (1118, identity)
                )
                self.assertEqual(
                    (row["quest_id"], row["objective_id"]), (3283, objective)
                )
                self.assertEqual(row["native_occupation_ms"], duration)
                self.assertEqual(row["scenario"]["id"], scenario)
                self.assertEqual(row["scenario"]["begin_event"], start)
                self.assertEqual(row["scenario"]["win_event"], win)
                self.assertEqual(
                    row["roster"], [dict(reference=breed, count=1) for breed in roster]
                )
                (trigger,) = row["action"]["effects"]
                self.assertEqual(
                    (trigger["action_reference"], trigger["effect_type"]), (effect, 10)
                )
                self.assertEqual(trigger["parameters"], [str(scenario)])
                progress = dict(running=[3283], completed=[3280, 3281], objectives=[])
                guard = trigger["criterion"]
                self.assertTrue(
                    source_quest_encounters.source_guard(guard, progress, is_hero=False)
                )
                self.assertFalse(
                    source_quest_encounters.source_guard(guard, progress, is_hero=True)
                )
                progress["objectives"] = [objective]
                self.assertFalse(
                    source_quest_encounters.source_guard(guard, progress, is_hero=False)
                )

    def test_combat_steps_keep_mishells_final_objective_pending(self):
        (definition,) = self.document["definitions"]
        self.assertEqual(
            native_effective_eligibility.criterion(definition),
            "(GetLevel() >= 51 && IsAchievementComplete(3280) && IsAchievementComplete(3281))",
        )
        state = dict(
            variables={},
            objectives=[],
            completed=[3280, 3281],
            running=[3283],
            completion_dates={},
            tracking=[],
            recent=[],
        )
        context = dict(
            character={"level": 51, "effective_level": 51}, store=None, now_ms=1
        )
        for objective in (6914, 6915):
            (
                state,
                rewards,
                completed_objectives,
                completed,
            ) = mission_progress.advance_objective(
                state, definition, objective, **context
            )
            self.assertEqual(completed_objectives, [objective])
            self.assertFalse(completed or rewards)
        self.assertIn(3283, state["running"])
        self.assertNotIn(6913, state["objectives"])


if __name__ == "__main__":
    unittest.main()
