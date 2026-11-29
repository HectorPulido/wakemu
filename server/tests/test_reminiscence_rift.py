"""Focused Rift boundary and quest dependency regressions."""

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.achievements import mission_toolkit_planner, rift_missions

from .test_mission_toolkit_core import objective, quest, state


class ReminiscenceRiftTests(unittest.TestCase):
    def test_portal_event_retains_owned_source_position_and_instance_identity(self):
        owner = dict(id=385, account_id=311, map_id=527, instance_id=0)
        run = dict(instance_id=81, wave_definition_id=3)
        db, store = Mock(), Mock()
        with patch.object(rift_missions.mission_toolkit, "settle") as settle:
            rift_missions.entered(db, store, owner, run, dict(object_id=33010))
        settle.assert_called_once_with(
            db,
            store,
            owner,
            token="rift-entry:81:33010",
            kind="rift_entered",
            reference=3,
        )

    def test_only_bound_owned_durable_survival_emits_completion(self):
        db, store = Mock(), Mock()
        character = dict(id=385, account_id=311, map_id=1314, instance_id=81)
        fight = SimpleNamespace(id=710, rift_wave_state=dict(instance_id=81))
        with patch.object(rift_missions.mission_toolkit, "settle") as settle:
            for verdict in ("defeated", "administrative_victory", "capacity_exhausted"):
                fight.rift_wave_state["outcome"] = verdict
                self.assertEqual(rift_missions.won(db, store, character, fight), [])
            db.execute.assert_not_called()
            fight.rift_wave_state["outcome"] = "survived"
            db.execute.return_value.fetchone.return_value = None
            self.assertEqual(rift_missions.won(db, store, character, fight), [])
            settle.assert_not_called()

            db.execute.return_value.fetchone.return_value = {"wave_definition_id": 3}
            self.assertEqual(
                rift_missions.won(db, store, dict(character, instance_id=0), fight), []
            )
            settle.assert_not_called()
            rift_missions.won(db, store, character, fight)
        self.assertEqual(db.execute.call_args.args[1], (81, 710, 385, 1314))
        settle.assert_called_once_with(
            db, store, character, token="fight:710", kind="rift_won", reference=3
        )

    def test_native_dependency_order_and_replay(self):
        profile_file = (
            Path(rift_missions.__file__).with_name("mission_profiles")
            / "reminiscence-rift.json"
        )
        profile = json.loads(profile_file.read_text())
        definition = quest(
            4994,
            [
                objective(10288),
                objective(10293),
                objective(10294),
                objective(10295, criteria="IsAchievementObjectiveComplete(10288)"),
                objective(10296, criteria="IsAchievementObjectiveComplete(10295)"),
            ],
        )

        def plan(current, kind, *, interior):
            return mission_toolkit_planner.plan(
                current,
                [definition],
                profile,
                dict(kind=kind, reference=3, quantity=1),
                character=dict(
                    id=385,
                    map_id=1314 if interior else 527,
                    instance_id=81 if interior else 0,
                ),
                store=None,
                now_ms=10,
            )

        pending = state(running=[4994], objectives=[10288, 10293, 10294])
        self.assertEqual(plan(pending, "rift_won", interior=True)[2], [])
        self.assertEqual(plan(pending, "rift_entered", interior=True)[2], [])
        entered, _, objectives, _ = plan(pending, "rift_entered", interior=False)
        self.assertEqual(objectives, [10295])
        won, _, objectives, completed = plan(entered, "rift_won", interior=True)
        self.assertEqual(objectives, [10296])
        self.assertEqual(completed, [4994])
        self.assertEqual(plan(won, "rift_won", interior=True)[1:], ([], [], []))
