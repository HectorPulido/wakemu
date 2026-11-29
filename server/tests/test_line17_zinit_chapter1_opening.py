"""The Wild Beach route separates arrival, presentation and owned victory."""

import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import dungeon_instances, owned_story_controller
from wakfu_server.dungeon_achievement_authority import queries_from_snapshot
from wakfu_server.owned_physical_entry import optional_phase_allowed

SERVER = Path(__file__).resolve().parents[1]
CONFIGURATION = (
    SERVER
    / "wakfu_server/maps/owned_story_profiles/zinit-wild-beach-1118.configuration.json"
)


class ZinitChapterOneOpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.configuration = json.loads(CONFIGURATION.read_text())
        cls.story = owned_story_controller.policy(cls.configuration)

    def test_only_the_qualified_owner_uses_the_private_crevasse_branch(self):
        route = self.configuration["route"]
        self.assertEqual(
            (route["entry_map_id"], route["entry_object_id"], route["destination_id"]),
            (986, 27532, 2596),
        )
        phase = owned_story_controller.optional_entry_phase(self.story)
        self.assertEqual(phase, (3092, 6447))
        db = Mock()
        db.execute.return_value.fetchone.return_value = None
        db.execute.return_value.fetchall.return_value = [
            {"route_key": route["key"], "policy_version": 1}
        ]

        @contextmanager
        def connection():
            yield db

        with (
            patch.object(dungeon_instances, "_ROUTES", dungeon_instances._ROUTES),
            patch(
                "wakfu_server.dungeon_runtime_config.pinned_configuration",
                return_value=self.configuration,
            ),
        ):
            dungeon_instances.load_runtime_routes(
                SimpleNamespace(connection=connection)
            )
            private_route = dungeon_instances.route_for_entry(986, 27532, 2596)
            self.assertEqual(private_route.optional_private_phase, phase)
            self.assertIsNone(
                dungeon_instances.route("jalato_normal").optional_private_phase
            )
        for running, completed, objectives, expected in (
            ([3092], [3091], [6447], True),
            ([3092], [3091], [], False),
            ([], [3091], [6447], False),
            ([], [3091, 3092], [6447], False),
        ):
            with self.subTest(
                running=running, completed=completed, objectives=objectives
            ):
                authority = queries_from_snapshot(
                    dict(running=running, completed=completed, objectives=objectives)
                )
                self.assertIs(optional_phase_allowed(phase, authority), expected)

    def test_early_combat_and_unoffered_scene_cannot_advance_the_defense(self):
        plan = owned_story_controller.plan
        self.assertEqual(self.story["admission"]["objective_id"], 6448)
        offered = plan(self.story, set(), kind="world_ready", reference=1118)
        self.assertEqual(offered["id"], "wild-beach-meeting-offered")
        self.assertIsNone(
            plan(self.story, set(), kind="scenario_complete", reference=18331)
        )
        self.assertIsNone(
            plan(self.story, {offered["id"]}, kind="room_victory", reference=1)
        )
        seen = plan(
            self.story, {offered["id"]}, kind="scenario_complete", reference=18331
        )
        self.assertEqual(seen["effects"][0]["objective_id"], 6449)
        defense = plan(
            self.story, {offered["id"], seen["id"]}, kind="room_victory", reference=1
        )
        self.assertEqual(defense["effects"][0]["objective_id"], 6726)
        self.assertIsNone(
            plan(
                self.story,
                {offered["id"], seen["id"], defense["id"]},
                kind="room_victory",
                reference=1,
            )
        )
