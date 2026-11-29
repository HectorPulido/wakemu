"""The rear pyramid portal opts in only after the native guard victory."""

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import dungeon_instances, owned_object_trials, owned_physical_entry


SOURCE = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/maps/owned_object_trial_profiles/wabbit-pyramid-spice-1402.json"
)
ROYAL_PROPOSAL = SOURCE.with_name("wabbit-royal-proposal-1393.configuration.json")


class WabbitPyramidTrialTests(unittest.TestCase):
    def setUp(self):
        self.policy = owned_object_trials.policy(
            {"topology": {"owned_object_trials": json.loads(SOURCE.read_text())}}
        )

    def test_only_the_pinned_native_passage_carries_the_private_phase(self):
        configuration = json.loads(
            SOURCE.with_suffix(".configuration.json").read_text()
        )
        key = configuration["route"]["key"]
        db = Mock()
        db.execute.return_value.fetchone.return_value = None
        db.execute.return_value.fetchall.return_value = [
            {"route_key": key, "policy_version": 1}
        ]

        @contextmanager
        def connection():
            yield db

        with (
            patch.object(dungeon_instances, "_ROUTES", dungeon_instances._ROUTES),
            patch(
                "wakfu_server.dungeon_runtime_config.pinned_configuration",
                return_value=configuration,
            ),
        ):
            dungeon_instances.load_runtime_routes(
                SimpleNamespace(connection=connection)
            )
            passage = dungeon_instances.route_for_entry(1393, 34775, 4644)
            self.assertEqual(passage.key, key)
            self.assertEqual(passage.optional_private_phase, (5254, 10844))
            self.assertIsNone(
                dungeon_instances.route("jalato_normal").optional_private_phase
            )

    def test_public_portal_routes_only_the_eligible_owner_to_private_trial(self):
        phase = owned_object_trials.optional_entry_phase(self.policy)
        self.assertEqual(phase, (5254, 10844))
        with patch("wakfu_server.dungeon_achievement_authority.queries") as queries:
            common_route = SimpleNamespace(optional_private_phase=None)
            character = {"id": 7}
            store = object()
            self.assertTrue(
                owned_physical_entry.offers_private_entry(
                    store, character, common_route
                )
            )
            queries.assert_not_called()

            route = SimpleNamespace(optional_private_phase=phase)
            for active, earned, admitted in (
                ([5254], [10844], True),
                ([5254], [], False),
                ([], [10844], False),
                ([5186], [10844], False),
            ):
                with self.subTest(active=active, earned=earned):
                    queries.return_value = {
                        "IsAchievementRunning": active.__contains__,
                        "IsAchievementObjectiveComplete": earned.__contains__,
                    }
                    self.assertEqual(
                        owned_physical_entry.offers_private_entry(
                            store, character, route
                        ),
                        admitted,
                    )
                    queries.assert_called_with(store, 7)

    def test_original_gallery_requires_each_stop_before_the_spice_interaction(self):
        current = owned_object_trials.initial_state(self.policy)
        source = {"kind": "interact", "source_id": 34818}
        self.assertFalse(
            owned_object_trials.reduce(self.policy, current, source)["changed"]
        )
        gallery = self.policy["trials"][0]
        origin = [28, 12, 0]
        for position in gallery["checkpoints"]:
            result = owned_object_trials.reduce(
                self.policy, current, {"kind": "movement", "cells": [origin, position]}
            )
            current, origin = result["state"], position
        self.assertIn(
            {"kind": "quest_objective", "quest_id": 5254, "objective_id": 10845},
            result["effects"],
        )
        collected = owned_object_trials.reduce(self.policy, current, source)
        self.assertEqual(
            collected["effects"],
            [{"kind": "quest_objective", "quest_id": 5254, "objective_id": 10846}],
        )
        self.assertFalse(
            owned_object_trials.reduce(self.policy, collected["state"], source)[
                "changed"
            ]
        )


class WabbitRoyalProposalTests(unittest.TestCase):
    def test_royal_proposal_requires_deliberate_private_court_stops(self):
        configuration = json.loads(ROYAL_PROPOSAL.read_text())
        policy = owned_object_trials.policy(configuration)
        state = owned_object_trials.initial_state(policy)
        source = [681, 472, 0]
        points = policy["trials"][0]["checkpoints"]
        self.assertEqual(
            owned_object_trials.reduce(
                policy, state, {"kind": "movement", "cells": [source, *points]}
            )["effects"],
            policy["trials"][0]["effects"]["failure"],
        )
        for target in points:
            result = owned_object_trials.reduce(
                policy, state, {"kind": "movement", "cells": [source, target]}
            )
            state, source = result["state"], target
        self.assertIn(
            {"kind": "quest_objective", "quest_id": 5188, "objective_id": 10782},
            result["effects"],
        )

    def test_royal_wing_exit_explicitly_returns_to_public_foyer(self):
        from wakfu_server import generic_transports, owned_story_exits

        topology = json.loads(ROYAL_PROPOSAL.read_text())["topology"]
        source = generic_transports.source(1393, 34816)
        self.assertEqual(
            owned_story_exits.declared_sources(topology, [source], map_id=1393),
            frozenset({34816}),
        )
        binding = topology["native_story_exits"][0]
        self.assertEqual(binding["destination_id"], 4579)
        binding.pop("same_map_public_return")
        with self.assertRaisesRegex(ValueError, "endpoint"):
            owned_story_exits.declared_sources(topology, [source], map_id=1393)
