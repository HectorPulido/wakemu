"""Directed corners on the installed School oxygen course."""

from copy import deepcopy
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from wakfu_server import owned_object_trial_world_programs as world
from wakfu_server import owned_world_resource_trial as trial

PROFILE = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/maps/owned_object_trial_profiles/huppermage-flooded-1026.json"
)
COURSE = json.loads(PROFILE.read_text())["trials"][0]["program"]


def move(state, target, config=COURSE):
    return trial.advance(
        config, state, {"kind": "move", "from": state["position"], "to": target}
    )


class ResourceTrialWalkingTests(unittest.TestCase):
    def test_flooded_scene_disables_only_loaded_stopping_strips_and_keeps_chest(self):
        from wakfu_server.application import owned_object_trial_dispatch as dispatch

        policy = json.loads(PROFILE.read_text())
        program = dict(stage="outward")
        durable = dict(trials={policy["trials"][0]["id"]: dict(program=program)})
        character = dict(map_id=1026, instance_id=42, x=0, y=0, z=0)
        state = SimpleNamespace(
            loaded=True,
            character=character,
            service="world",
            connection=SimpleNamespace(),
        )
        session = SimpleNamespace(state=state, runtime=MagicMock())
        send = session.runtime.send_batch

        def load(chunks, selected=policy):
            send.reset_mock()
            with patch.object(
                dispatch, "_configuration", return_value={}
            ), patch.object(
                dispatch.trials,
                "snapshot",
                return_value=dict(policy=selected, state=durable),
            ):
                self.assertTrue(dispatch.hydrate(session, chunks=chunks))
            if not send.called:
                return []
            send.assert_called_once()
            rows = []
            for opcode, body in send.call_args.args[2]:
                identity, size = struct.unpack_from(">qH", body)
                self.assertEqual((opcode, size, len(body)), (12344, 19, 29))
                rows.append((identity, *struct.unpack_from(">hBB", body, 17)))
            return rows

        first, second = (26179, 0, 0, 0), (26180, 0, 0, 0)
        self.assertEqual(load({(0, -1)}), [first])
        self.assertEqual(load({(0, -2), (0, -3)}), [second, (26172, 1, 1, 0)])
        program["stage"] = "chest"
        self.assertEqual(load({(0, -3)}), [(26172, 1, 1, 1)])
        self.assertEqual(load({(0, 0)}), [])
        self.assertEqual(
            dispatch._passage_packets(
                None, None, character, policy, durable, chunks={(0, -1)}
            ),
            [],
        )
        character["map_id"] = 1025
        self.assertEqual(
            load({(0, -1)}, dict(id="huppermage-tiles-1025", trials=[])), []
        )

    def test_movement_validates_one_graph_and_discards_it_after_the_path(self):
        config = deepcopy(COURSE)
        course = dict(kind="resource_course", program=config)
        cells = config["reviewed_reconstruction"]["manual_route"]
        expected = trial.begin(config, cells[0])
        events = []
        for target in cells[1:7]:
            step = move(expected, target, config)
            expected = step["state"]
            events.extend(step["events"])

        with patch.object(
            trial, "_validated_graph", wraps=trial._validated_graph
        ) as build:
            result = world.advance(course, {}, dict(kind="movement", cells=cells[:7]))
            self.assertEqual(build.call_count, 1)
            self.assertEqual(result["events"], events)
            saved = result["state"]
            self.assertEqual(saved["program"], expected)
            idle = dict(kind="movement", cells=[cells[6], cells[6]])
            self.assertFalse(world.advance(course, saved, idle)["changed"])
            self.assertEqual(build.call_count, 1)

            # Even the same profile object must be rechecked on the next path.
            config["edges"].remove([cells[7], cells[8]])
            with self.assertRaisesRegex(ValueError, "outside the declared"):
                world.advance(course, saved, dict(kind="movement", cells=cells[6:9]))
            self.assertEqual(build.call_count, 2)
            self.assertEqual(saved["program"], expected)

    def test_diagonal_charges_one_step_and_visits_only_its_landing_cell(self):
        state = trial.begin(COURSE, [0, 0, 0])
        state = move(state, [0, -1, 0])["state"]
        before = deepcopy(state)
        # The bubble at (0,-2,0) is one possible corner, never a landing.
        result = move(state, [1, -2, 0])
        self.assertEqual(state, before)
        self.assertEqual(result["events"], ["resource_decremented"])
        state = result["state"]
        self.assertEqual((state["ticks"], state["resource"]), (2, 2))
        self.assertEqual(state["consumed_bubbles"], [])

        state = move(state, [1, -1, 0])["state"]
        result = move(state, [0, -2, 0])
        self.assertEqual(result["events"], ["bubble_absorbed", "resource_decremented"])
        state = result["state"]
        self.assertEqual((state["ticks"], state["resource"]), (4, 2))
        self.assertEqual(state["consumed_bubbles"], ["outward:0,-2,0"])
        state = move(state, [1, -1, 0])["state"]
        result = move(state, [0, -2, 0])
        self.assertEqual(result["events"], ["resource_decremented", "failure"])
        self.assertEqual(result["state"]["stage"], "failed")

    def test_diagonal_requires_both_directed_routes_at_their_actual_heights(self):
        state = trial.begin(COURSE, COURSE["start"])
        for point in COURSE["reviewed_reconstruction"]["manual_route"][1:7]:
            state = move(state, point)["state"]
        origin, target = [0, -6, 0], [1, -7, -2]
        self.assertEqual(state["position"], origin)
        self.assertNotIn([origin, target], COURSE["edges"])
        self.assertEqual(move(state, target)["state"]["position"], target)
        for missing in ([[1, -6, -2], target], [origin, [0, -7, 0]]):
            with self.subTest(missing=missing):
                config = deepcopy(COURSE)
                config["edges"].remove(missing)
                with self.assertRaisesRegex(ValueError, "outside the declared"):
                    move(state, target, config)
        for wrong_target in ([1, -7, 0], [0, -8, 0], COURSE["chest_cells"][0]):
            with self.assertRaisesRegex(ValueError, "outside the declared"):
                move(state, wrong_target)
