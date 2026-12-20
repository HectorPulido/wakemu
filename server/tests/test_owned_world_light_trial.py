"""Bounded timed-light lifecycle, with explicitly synthetic timing operands."""

from copy import deepcopy
import json
from pathlib import Path
import unittest
from collections import deque
from unittest.mock import Mock, patch

from wakfu_server import owned_world_light_trial as trial
from wakfu_server import owned_object_trials


class WorldLightTrialTests(unittest.TestCase):
    def test_carried_light_uses_only_native_visual_roots_until_exit(self):
        import struct
        from itertools import count
        from types import SimpleNamespace

        from wakfu_server import owned_world_light_program
        from wakfu_server.application import owned_object_trial_dispatch as dispatch
        from wakfu_server.application import owned_world_light_dispatch as lights
        from wakfu_server.owned_object_trial_effects import executor
        from wakfu_server.wire import proto_fields

        root = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_object_trial_profiles"
        )
        selected = owned_object_trials.policy(
            json.loads(
                (root / "huppermage-labyrinth-1027.configuration.json").read_text()
            )
        )
        owner = dict(id=1830, map_id=1027, instance_id=1001)
        active = owned_object_trials.reduce(
            selected,
            owned_object_trials.initial_state(selected),
            dict(kind="interact", source_id=26171, now_ms=1000, position=[-1, 0, 0]),
        )["state"]
        current = active["trials"]["light-labyrinth"]
        program = current["program"]
        session = Mock()
        session.state.character = owner
        session.state.connection = SimpleNamespace()
        session.runtime.LOCAL_WORLD_ACTIONS = count(1)
        session.runtime.STORE.now.return_value.timestamp.return_value = 2
        send = session.runtime.send_batch

        def publish(restore=False):
            result = {}
            with patch.object(
                dispatch.trials, "_load_state", return_value=active
            ), patch.object(
                dispatch, "executor", return_value=lambda *args: []
            ), patch.object(
                dispatch, "_passage_packets", return_value=[]
            ):
                dispatch.projection(
                    None,
                    session.runtime.STORE,
                    owner,
                    selected,
                    restore=restore,
                    result=result,
                )
            dispatch._publish_light(session, result)

        def verify(*effects):
            packets = send.call_args.args[-1]
            self.assertEqual(packets[-1], (13420, struct.pack(">i", -1)))
            self.assertEqual([op for op, _ in packets[:-1]], [op for op, _ in effects])
            for (opcode, body), (_, root_id) in zip(packets, effects):
                offset = 13 if opcode == 12613 else 12
                self.assertEqual(struct.unpack_from(">i", body)[0], -1)
                effect_class, size = struct.unpack_from(">ih", body, offset)
                self.assertEqual(effect_class, 400)
                fields = dict(proto_fields(body[offset + 6 : offset + 6 + size]))
                self.assertEqual(
                    (fields[24], fields[48], fields[56]), (root_id, 1830, 1830)
                )
                self.assertEqual(fields[72], 1)
                self.assertEqual(
                    fields[80], (4084 << 16) | (1 if root_id == 174084 else 5)
                )
            send.reset_mock()

        publish()
        verify((12613, 174084))
        program["light"] = 3
        publish()
        send.assert_not_called()
        program["light"] = 4
        publish()
        verify((13560, 174084), (12613, 174085))
        lights.leave(session)
        verify((13560, 174085))
        publish(restore=True)
        verify((12613, 174085))
        program["stage"] = "success"
        publish()
        verify((13560, 174085))
        lights.leave(session)
        send.assert_not_called()
        entry = [e for e in selected["entry_effects"] if e["kind"] == "information"]
        program["stage"] = "failed"
        expired = owned_world_light_program.feedback(selected["trials"][0], current)
        for hint in (entry, expired):
            [(opcode, body)] = executor(selected)(None, None, owner, hint)
            self.assertEqual(opcode, 349)
            self.assertIn(b"right-click the lever one tile west", body)

    def test_start_lever_releases_first_step_rehydrates_and_resets_on_timeout(self):
        from wakfu_server import owned_world_light_program, world_static
        from wakfu_server.application import owned_object_trial_dispatch as dispatch
        from wakfu_server.owned_object_trial_effects import executor

        root = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_object_trial_profiles"
        )
        config = json.loads(
            (root / "huppermage-labyrinth-1027.configuration.json").read_text()
        )
        selected = owned_object_trials.policy(config)
        course = selected["trials"][0]
        owner = dict(id=45, map_id=1027, instance_id=1001)
        initial = owned_object_trials.initial_state(selected)
        start = dict(kind="interact", source_id=26171, now_ms=1000, position=[-1, 0, 0])
        active = owned_object_trials.reduce(selected, initial, start)
        expired = owned_object_trials.reduce(
            selected, active["state"], dict(kind="tick", now_ms=121000)
        )
        original = world_static.dynamic_state(1027, 26171)
        released = bytes.fromhex("01020000000602000100000000000000000000")

        def lever_packet(effects):
            [effect] = [row for row in effects if row.get("object_id") == 26171]
            [(opcode, body)] = executor(selected)(None, None, owner, [effect])
            self.assertEqual(opcode, 12344)
            self.assertEqual(int.from_bytes(body[:8], "big"), 26171)
            return body

        opened = lever_packet(active["effects"])
        self.assertEqual(opened[10:], released)
        self.assertEqual(lever_packet(expired["effects"])[10:], original)
        restored = active["state"]["trials"][course["id"]]
        self.assertEqual(
            lever_packet(owned_world_light_program.gate_effects(course, restored)),
            opened,
        )
        session = Mock()
        session.state.character = owner
        snapshot = dict(policy=selected, state=active["state"])
        with patch.object(
            dispatch, "_configuration", return_value=config
        ), patch.object(
            dispatch.trials, "snapshot", return_value=snapshot
        ), patch.object(
            dispatch, "_passage_packets", return_value=[]
        ), patch.object(
            dispatch, "_return_packets", return_value=[]
        ):
            session.runtime.STORE.connection.return_value = unittest.mock.MagicMock()
            dispatch.hydrate(session, chunks={(-1, 0)})
            self.assertEqual(
                session.runtime.send_batch.call_args.args[-1], [(12344, opened)]
            )

        request = dict(
            start_position=dict(x=-1, y=0, z=0), steps=[dict(dx=-1, dy=0, dz=0)]
        )
        with patch.object(
            owned_object_trials, "_scope", return_value=(selected, owner)
        ), patch.object(
            owned_object_trials, "presentation_pending", return_value=False
        ), patch.object(
            owned_object_trials, "_load_state"
        ) as load, patch(
            "wakfu_server.spatial_native.get_spatial"
        ), patch(
            "wakfu_server.spatial_topology.directed_path"
        ) as path:
            for current, blocked in (
                (initial, True),
                (active["state"], False),
                (expired["state"], True),
            ):
                load.return_value = current
                owned_object_trials.validate_movement(
                    None, None, owner, request, config
                )
                cells = path.call_args.args[-1]
                self.assertEqual((-2, 0, 0) in cells, blocked)
                self.assertIn((-7, -1, 0), cells)

    def test_actual_labyrinth_actions_use_same_owned_reducer_and_only_final_exit_earns_objective(
        self,
    ):
        root = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_object_trial_profiles"
        )
        selected = json.loads((root / "huppermage-labyrinth-1027.json").read_text())
        owned_object_trials.policy(dict(topology=dict(owned_object_trials=selected)))
        config = selected["trials"][0]["program"]
        state = owned_object_trials.initial_state(selected)
        result = owned_object_trials.reduce(
            selected,
            state,
            dict(
                kind="interact", source_id=26171, now_ms=1000, position=config["start"]
            ),
        )
        state = result["state"]
        self.assertNotIn("quest_objective", [r["kind"] for r in result["effects"]])

        def messages(result):
            return [e["text"] for e in result["effects"] if e["kind"] == "information"]

        self.assertEqual(len(messages(result)), 1)
        for index, action in enumerate(config["representative_route"]):
            event = dict(action, now_ms=1100 + index * 100)
            result = owned_object_trials.reduce(selected, state, event)
            state = json.loads(
                json.dumps(result["state"])
            )  # reconnect-shaped checkpoint
            final = index == len(config["representative_route"]) - 1
            self.assertEqual(
                len(messages(result)), int(action["kind"] == "interact" or final)
            )
            if action.get("source_id") == 26163:
                self.assertIn("Light: 1/4.", messages(result)[0])
                replay = owned_object_trials.reduce(
                    selected, state, dict(event, now_ms=event["now_ms"] + 10)
                )
                self.assertEqual(messages(replay), [])
            if action["kind"] == "movement" and action["cells"][-1] == [-10, 0, 0]:
                trap = owned_object_trials.reduce(
                    selected,
                    state,
                    dict(
                        kind="movement",
                        cells=[[-10, 0, 0], [-11, 0, 0]],
                        now_ms=event["now_ms"] + 1,
                    ),
                )
                self.assertEqual(len(messages(trap)), 1)
                self.assertIn(
                    dict(kind="relocate", position=config["start"]), trap["effects"]
                )
            objectives = [
                effect
                for effect in result["effects"]
                if effect["kind"] == "quest_objective"
            ]
            self.assertEqual(
                (
                    [dict(kind="quest_objective", quest_id=2790, objective_id=5638)]
                    if index == len(config["representative_route"]) - 1
                    else []
                ),
                objectives,
            )
        self.assertTrue(state["trials"]["light-labyrinth"]["complete"])
        self.assertEqual(
            [], owned_object_trials.reduce(selected, state, event)["effects"]
        )
        initial = owned_object_trials.initial_state(selected)
        active = owned_object_trials.reduce(
            selected,
            initial,
            dict(
                kind="interact", source_id=26171, now_ms=1000, position=config["start"]
            ),
        )["state"]
        expired = owned_object_trials.reduce(
            selected, active, dict(kind="tick", now_ms=121000)
        )
        self.assertEqual(len(messages(expired)), 1)
        self.assertFalse(
            expired["state"]["trials"]["light-labyrinth"].get("complete", False)
        )
        self.assertEqual(
            [dict(kind="relocate", position=config["start"])],
            [e for e in expired["effects"] if e["kind"] == "relocate"],
        )

    def test_timing_lamps_gate_trap_expiry_success_checkpoint_and_replay(self):
        root = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_object_trial_profiles"
        )
        source = json.loads(
            (root / "huppermage-labyrinth-1027.sources.json").read_text()
        )
        geometry = json.loads(
            (root / "huppermage-labyrinth-1027.exploration.json").read_text()
        )
        self.assertEqual(source["lamp_source_ids"], list(range(26163, 26170)))
        self.assertTrue(source["native_trap_cells"])
        self.assertTrue(
            set(map(tuple, source["native_trap_cells"]))
            <= set(map(tuple, geometry["cells"]))
        )
        self.assertEqual(source["scenario"]["callbacks"]["exit_success"], 16515)
        # These small floor/time values isolate the generic reducer. They are
        # not asserted to be the original1027 timer, lamp quantity or gate join.
        cells = [[x, 0, 0] for x in range(4)]
        config = dict(
            schema=trial.SCHEMA,
            id="test-light",
            evidence="Synthetic reducer fixture",
            cells=cells,
            edges=[[a, b] for a, b in zip(cells, cells[1:])],
            start=cells[0],
            exit_cells=[cells[3]],
            trap_cells=[],
            duration_ms=1000,
            required_light=2,
            start_source=10,
            lamps=[dict(source_id=11, approaches=[cells[1]], light=2, extra_ms=500)],
            switches=[dict(source_id=12, approaches=[cells[2]])],
            gates=[dict(edge=[cells[2], cells[3]], switches=[12])],
        )
        frozen = deepcopy(config)
        state = trial.begin(config, now_ms=100, source_id=10, position=cells[0])

        def move(state, a, b, at=200):
            return trial.advance(
                config,
                state,
                dict(kind="move", **{"from": cells[a], "to": cells[b]}, now_ms=at),
            )

        at_lamp = move(state, 0, 1)["state"]
        with self.assertRaises(ValueError):
            trial.advance(
                config, state, dict(kind="interact", source_id=11, now_ms=200)
            )
        collected = trial.advance(
            config, at_lamp, dict(kind="interact", source_id=11, now_ms=250)
        )
        self.assertEqual(
            (2, 1600), (collected["state"]["light"], collected["state"]["deadline_ms"])
        )
        replay = trial.advance(
            config, collected["state"], dict(kind="interact", source_id=11, now_ms=250)
        )
        self.assertEqual(collected["state"], replay["state"])
        self.assertEqual([], replay["events"])
        before_gate = move(collected["state"], 1, 2, 300)["state"]
        with self.assertRaisesRegex(ValueError, "closed"):
            move(before_gate, 2, 3, 400)
        opened = trial.advance(
            config, before_gate, dict(kind="interact", source_id=12, now_ms=350)
        )["state"]
        restored = json.loads(json.dumps(opened))
        finished = move(restored, 2, 3, 400)
        self.assertEqual(
            ("success", ["success"]), (finished["state"]["stage"], finished["events"])
        )
        self.assertEqual(
            [],
            trial.advance(config, finished["state"], dict(kind="tick", now_ms=5000))[
                "events"
            ],
        )
        expired = trial.advance(config, state, dict(kind="tick", now_ms=1100))
        self.assertEqual(
            ("failed", cells[0]),
            (expired["state"]["stage"], expired["state"]["position"]),
        )
        self.assertNotIn("success", expired["events"])
        with self.assertRaisesRegex(ValueError, "monotonic"):
            trial.advance(config, state, dict(kind="tick", now_ms=99))
        no_lamp = move(move(state, 0, 1)["state"], 1, 2, 300)["state"]
        no_lamp = trial.advance(
            config, no_lamp, dict(kind="interact", source_id=12, now_ms=350)
        )["state"]
        self.assertEqual("active", move(no_lamp, 2, 3, 400)["state"]["stage"])
        trapped_config = {**config, "trap_cells": [cells[1]]}
        trapped = trial.advance(
            trapped_config,
            trial.begin(trapped_config, now_ms=100, source_id=10, position=cells[0]),
            dict(kind="move", **{"from": cells[0], "to": cells[1]}, now_ms=200),
        )
        self.assertEqual(
            ("active", cells[0], 1100),
            (
                trapped["state"]["stage"],
                trapped["state"]["position"],
                trapped["state"]["deadline_ms"],
            ),
        )
        self.assertEqual(frozen, config)

    def test_reconnect_restores_remaining_timer_and_spent_lamp_without_mutating_checkpoint(
        self,
    ):
        from wakfu_server import owned_world_light_program

        root = (
            Path(__file__).resolve().parents[1]
            / "wakfu_server/maps/owned_object_trial_profiles"
        )
        selected = json.loads((root / "huppermage-labyrinth-1027.json").read_text())
        course = selected["trials"][0]
        config = course["program"]
        lamp = config["lamps"][0]
        start, goal = tuple(config["start"]), tuple(lamp["approaches"][0])
        edges = [(tuple(a), tuple(b)) for a, b in config["edges"]]
        traps = {tuple(cell) for cell in config["trap_cells"]}

        # Follow the actual directed native floor from the start to one lamp.
        pending = deque([start])
        previous = {start: None}
        while pending and goal not in previous:
            cell = pending.popleft()
            for origin, destination in edges:
                if (
                    origin == cell
                    and destination not in traps
                    and destination not in previous
                ):
                    previous[destination] = cell
                    pending.append(destination)
        self.assertIn(goal, previous)
        path = []
        cell = goal
        while cell is not None:
            path.append(cell)
            cell = previous[cell]
        path.reverse()

        program = trial.begin(
            config,
            now_ms=1000,
            source_id=config["start_source"],
            position=config["start"],
        )
        for index, (origin, destination) in enumerate(zip(path, path[1:]), start=1):
            program = trial.advance(
                config,
                program,
                dict(
                    kind="move",
                    **{"from": list(origin), "to": list(destination)},
                    now_ms=1000 + index * 250,
                ),
            )["state"]
        program = trial.advance(
            config,
            program,
            dict(kind="interact", source_id=lamp["source_id"], now_ms=2000),
        )["state"]
        self.assertEqual([lamp["source_id"]], program["lamps"])
        checkpoint = {"program": deepcopy(program)}
        before = deepcopy(checkpoint)

        effects = owned_world_light_program.reconnect_effects(
            course, checkpoint, now_ms=5000
        )
        self.assertEqual(before, checkpoint)
        self.assertEqual(
            [
                dict(
                    kind="scenario_event",
                    scenario=2075,
                    event=16495,
                    arguments=[146000],
                ),
                dict(
                    kind="scenario_event",
                    scenario=2075,
                    event=16492,
                    arguments=[30000, 1000, 5000, 1, 120000, lamp["source_id"]],
                ),
            ],
            effects,
        )
        self.assertEqual(
            [],
            owned_world_light_program.reconnect_effects(
                course, checkpoint, now_ms=program["deadline_ms"]
            ),
        )
