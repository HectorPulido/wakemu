"""Wakemu's authored route earns its objective only through accepted stops."""

import json
from pathlib import Path
import unittest

from wakfu_server import bilbyza_totem_trial, owned_object_trials


class BilbyzaTotemSurveyTests(unittest.TestCase):
    def test_ordered_survey_resets_then_awards_once(self):
        config = json.loads(
            (
                Path(__file__).resolve().parents[1]
                / "wakfu_server/maps/owned_object_trial_profiles"
                / "bilbyza-totem-survey.configuration.json"
            ).read_text()
        )
        self.assertEqual(config["route"]["key"], bilbyza_totem_trial.ROUTE)
        self.assertEqual(config["topology"]["rooms"], [])
        self.assertEqual(
            config["topology"]["native_story_exits"][0]["source_id"], 22110
        )
        policy = owned_object_trials.policy(config)
        state = owned_object_trials.initial_state(policy)
        trial = policy["trials"][0]
        first, second, third, final = trial["checkpoints"]

        def select(current, origin, target):
            return owned_object_trials.reduce(
                policy, current, {"kind": "movement", "cells": [origin, target]}
            )

        wrong = select(state, [0, 0, 0], final)
        self.assertTrue(any("reset" in row["text"] for row in wrong["effects"]))
        state = wrong["state"]
        origin = final
        for target in (first, second, third):
            step = select(state, origin, target)
            self.assertNotIn(
                "quest_objective", [row["kind"] for row in step["effects"]]
            )
            state, origin = step["state"], target
        earned = select(state, third, final)
        objective = {"kind": "quest_objective", "quest_id": 1471, "objective_id": 2717}
        self.assertIn(objective, earned["effects"])
        self.assertEqual(select(earned["state"], first, final)["effects"], [])

    def test_private_admission_checks_both_earned_predicates(self):
        for active, finished, expected in (
            ([1268], [1267], True),
            ([1268], [], False),
            ([], [1267], False),
        ):
            with self.subTest(active=active, finished=finished):
                self.assertEqual(
                    bilbyza_totem_trial.eligible(
                        {
                            "IsAchievementRunning": active.__contains__,
                            "IsAchievementComplete": finished.__contains__,
                        }
                    ),
                    expected,
                )
