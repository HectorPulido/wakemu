import json
from pathlib import Path
import unittest
from unittest.mock import patch

from wakfu_server import (
    owned_object_trial_effects,
    owned_object_trials,
    owned_story_controller,
)

PROFILES = (
    Path(__file__).resolve().parents[1] / "wakfu_server/maps/owned_story_profiles"
)


class BilbyzaStageEndingTests(unittest.TestCase):
    def test_saved_story_success_requests_room_refresh_without_journal_packets(self):
        config = json.loads(
            (PROFILES / "bilbyza-stage-554.configuration.json").read_text()
        )
        profile = owned_object_trials.policy(config)
        effect = {"kind": "story_event", "reference": 55401}
        execute = owned_object_trial_effects.executor(profile)
        with (
            patch.object(owned_story_controller, "_scope", return_value=({}, set())),
            patch.object(
                owned_story_controller,
                "_settle",
                side_effect=[
                    {"applied": True, "packets": []},
                    {"applied": False, "packets": []},
                ],
            ),
        ):
            settled = execute(None, None, {"instance_id": 5}, [effect])
            replayed = execute(None, None, {"instance_id": 5}, [effect])
        self.assertEqual(settled, [])
        self.assertTrue(settled.refresh_story_rooms)
        self.assertFalse(replayed.refresh_story_rooms)

    def test_floor_notes_require_ordered_stops_and_emit_one_story_success(self):
        config = json.loads(
            (PROFILES / "bilbyza-stage-554.configuration.json").read_text()
        )
        profile = owned_object_trials.policy(config)
        trial = profile["trials"][0]
        notes = trial["checkpoints"]
        start = [-7, 0, 1]
        initial = owned_object_trials.initial_state(profile)

        def move(state, cells, *, entered=True):
            return owned_object_trials.reduce(
                profile,
                state,
                dict(kind="movement", cells=cells),
                completed_story_steps=["stage-entered"] if entered else [],
            )

        self.assertFalse(move(initial, [start, notes[0]], entered=False)["changed"])
        self.assertFalse(move(initial, [start, notes[0], start])["changed"])
        self.assertFalse(move(initial, [notes[0], notes[0]])["changed"])
        first = move(initial, [start, notes[0]])
        self.assertEqual(first["state"]["trials"][trial["id"]]["index"], 1)
        wrong = move(first["state"], [notes[0], notes[2]])
        self.assertEqual(wrong["state"]["trials"][trial["id"]]["index"], 0)
        self.assertFalse(any(row["kind"] == "story_event" for row in wrong["effects"]))

        state = wrong["state"]
        for previous, current in zip([start, *notes], notes):
            outcome = move(state, [previous, current])
            state = outcome["state"]
        events = [row for row in outcome["effects"] if row["kind"] == "story_event"]
        self.assertEqual(events, [dict(kind="story_event", reference=55401)])
        self.assertFalse(move(state, [notes[-1], notes[0]])["changed"])

    def test_each_authentic_stage_receipt_unlocks_only_its_successor(self):
        config = json.loads(
            (PROFILES / "bilbyza-stage-554.configuration.json").read_text()
        )
        selected = owned_story_controller.policy(config)
        rooms = config["topology"]["rooms"]
        completed = {"stage-entered"}
        self.assertIsNone(
            owned_story_controller.plan(
                selected, completed, kind="room_victory", reference=1
            )
        )
        for kind, reference, objective in (
            ("trial_success", 55401, 2400),
            ("room_victory", 1, 2401),
            ("room_victory", 2, 2402),
        ):
            step = owned_story_controller.plan(
                selected, completed, kind=kind, reference=reference
            )
            self.assertEqual(step["effects"][0]["objective_id"], objective)
            completed.add(step["id"])
        self.assertEqual(rooms[0]["requires"], ["melody-cleared"])
        self.assertEqual(rooms[1]["requires"], ["challengers-defeated"])
        self.assertEqual(
            config["topology"]["native_story_exits"][0]["destination_id"], 1364
        )

    def test_stage_versions_keep_route_and_trial_and_replace_formations(self):
        before = json.loads(
            (PROFILES / "bilbyza-stage-554.configuration.json").read_text()
        )
        for version, expected in ((2, [[2537, 2538], [2540]]), (3, [[1802], [4456]])):
            with self.subTest(version=version):
                after = json.loads(
                    (
                        PROFILES / f"bilbyza-stage-554.configuration.v{version}.json"
                    ).read_text()
                )
                self.assertEqual(after["version"], version)
                self.assertEqual(after["route"], before["route"])
                self.assertEqual(
                    owned_object_trials.policy(after),
                    owned_object_trials.policy(before),
                )
                self.assertEqual(
                    owned_story_controller.policy(after),
                    owned_story_controller.policy(before),
                )
                self.assertEqual(
                    [
                        [monster["ref_id"] for monster in room["monsters"]]
                        for room in after["compiled_plan"]["rooms"]
                    ],
                    expected,
                )
