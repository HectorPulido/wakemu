"""Bounded reducers for sliding tiles and the native school resource course."""

from copy import deepcopy
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, patch

from wakfu_server import (
    owned_object_trial_effects,
    owned_object_trials,
    owned_world_resource_trial,
    owned_world_tile_trial,
)

ROOT = Path(__file__).resolve().parents[1] / "wakfu_server"
RESOURCE_COURSE = json.loads(
    (
        ROOT / "maps/owned_object_trial_profiles/huppermage-school-2786.resource.json"
    ).read_text()
)
TILE_CONFIGURATION = json.loads(
    (
        ROOT
        / "maps/owned_object_trial_profiles/huppermage-tiles-1025.configuration.json"
    ).read_text()
)


class OwnedObjectWorldProgramsTests(unittest.TestCase):
    def test_infiltration_uses_world_hints_without_persistent_fight_panel(self):
        from wakfu_server.application import owned_object_trial_dispatch as dispatch
        from wakfu_server.achievements import tutorial_presentation_once

        selected = json.loads(
            (
                ROOT
                / "maps/owned_object_trial_profiles/huppermage-infiltration-1028.json"
            ).read_text()
        )
        effects = selected["trials"][0]["effects"]
        apply = dispatch._landing_executor(selected)
        with patch.object(tutorial_presentation_once, "claim") as claim:
            packets = apply(
                None, None, {}, selected["entry_effects"] + effects["begin"]
            )
            claim.assert_not_called()
        [(opcode, body)] = packets
        self.assertEqual(opcode, 349)
        self.assertIn("Avoid the two tiles", body[4:].decode())
        self.assertEqual(packets.presentation_due_ms, 0)
        for outcome, event in (("success", 16563), ("failure", 16586)):
            presentation = [
                effect
                for effect in effects[outcome]
                if effect["kind"] in {"scenario_event", "information"}
            ]
            packets = apply(None, None, {}, presentation)
            self.assertEqual(
                packets[0], (13411, struct.pack(">BiiB", 0, event, 2082, 0))
            )
            if outcome == "success":
                self.assertIn("walk north onto (6, -14)", packets[1][1][4:].decode())

        # The profile and other scenarios retain their original events.
        self.assertEqual(
            effects["begin"], [dict(kind="scenario_event", scenario=2082, event=16562)]
        )
        ordinary = Mock()
        with patch.object(dispatch, "executor", return_value=ordinary):
            self.assertIs(
                dispatch._landing_executor(dict(selected, id="other")), ordinary
            )

    def test_contiguous_courses_correct_short_walks_before_persistence(self):
        from protocol_codec import decode_body
        from test_application_session import session_fixture
        from wakfu_server.application import owned_object_trial_dispatch as dispatch
        from wakfu_server.application.dispatch_result import DispatchResult

        # A single click in 1027 produced these two requests 220 ms apart.
        first = bytes.fromhex("00000001fffffffcffffffe8000006a0a0a0e0e020")
        short = bytes.fromhex("00000001fffffffbffffffe8000004a0a0e0e0")
        movement = decode_body("out", 13331, first)
        path = [movement["start_position"]]
        for step in movement["steps"]:
            path.append({axis: path[-1][axis] + step["d" + axis] for axis in "xyz"})
        self.assertEqual(path[-1], dict(x=-6, y=-26, z=0))
        for profile in ("huppermage-labyrinth-1027", "huppermage-infiltration-1028"):
            config = json.loads(
                (
                    ROOT
                    / f"maps/owned_object_trial_profiles/{profile}.configuration.json"
                ).read_text()
            )
            selected = owned_object_trials.policy(config)
            route = Mock()
            connection = SimpleNamespace(owned_object_trials_active=True)
            owner = dict(path[-1], id=7, map_id=selected["map_id"], instance_id=42)
            session = session_fixture(
                opcode=13331,
                connection=connection,
                movement_state=route,
                position=dict(path[-1]),
                character=owner,
                body=short,
            )
            runtime = session.runtime
            runtime.decode_body = decode_body
            runtime.send = Mock()
            runtime.PLANTINGS, runtime.HARVESTS = Mock(), Mock()
            runtime.POSITIONS, runtime.STORE = MagicMock(), MagicMock()
            runtime.STORE.character.return_value = owner
            runtime.flush_positions = Mock()
            runtime.DUNGEON_ROOM_RUNTIME_AVAILABLE = True
            runtime.is_dungeon_run = Mock(return_value=True)
            with (
                patch.object(dispatch, "_configuration", return_value=config),
                patch("wakfu_server.inventory_items._lease"),
                patch("wakfu_server.environment_interactions._guard"),
                patch.object(
                    dispatch.trials,
                    "on_landing",
                    return_value=dict(changed=False, packets=[]),
                ) as landing,
                patch.object(dispatch, "_publish"),
                patch("wakfu_server.environment_doors.validate_movement"),
                patch(
                    "wakfu_server.dungeon_runtime.configuration_for_instance",
                    return_value=(None, config),
                ),
                patch("wakfu_server.dungeon_optional_rooms.validate_movement"),
                patch("wakfu_server.dungeon_resource_obstacles.validate_movement"),
                patch("wakfu_server.native_scene_start.validate_movement"),
                patch(
                    "wakfu_server.owned_story_controller.validate_movement",
                    return_value=True,
                ),
            ):
                dispatch.arm_movement(session, path)
                self.assertIs(session.dispatch_request(), DispatchResult.CONTINUE)
                self.assertEqual(
                    runtime.record.call_args.kwargs["event"],
                    "trial_walk_replay_ignored",
                )
                correction = struct.pack(">qiihBi", 7, -6, -26, 0, 0, 1)
                runtime.send.assert_called_once_with(
                    connection, "world", 13530, correction
                )
                runtime.send.reset_mock()
                # A new direction midway cannot rewind lamp or guard progress.
                session.state.body = short[:-1] + b"\x20"
                self.assertIs(session.dispatch_request(), DispatchResult.CONTINUE)
                self.assertEqual(
                    runtime.record.call_args.kwargs["event"], "movement_rejected"
                )
                runtime.send.assert_called_once_with(
                    connection, "world", 13530, correction
                )
                runtime.POSITIONS.move.assert_not_called()
                runtime.POSITIONS.merge.assert_not_called()
                runtime.flush_positions.assert_called_once()
                landing.assert_called_once()
                route.commit.assert_not_called()
                self.assertEqual(session.state.position, path[-1])
                extended = decode_body(
                    "out", 13331, short[:14] + b"\x06" + short[15:] + b"\x20\xa0"
                )
                self.assertEqual(
                    dispatch.validate_redirect(session.state, extended, config), 5
                )

    def test_flooded_path_split_at_trigger_and_interrupted_reselection(self):
        from wakfu_server.application.owned_object_trial_dispatch import (
            settled_walk_prefix,
        )

        path = [dict(x=0, y=-i, z=0) for i in range(7)]
        route = object()
        session = SimpleNamespace(
            movement_state=route,
            position=path[-1],
            connection=SimpleNamespace(
                owned_object_trials_active=True, settled_trial_walk=(route, path)
            ),
        )

        def segment(start, end):
            return dict(
                start_position=path[start],
                end_position=path[end],
                steps=[dict(dx=0, dy=-1, dz=0)] * (end - start),
            )

        self.assertTrue(settled_walk_prefix(session, segment(0, 1)))
        self.assertEqual(settled_walk_prefix(session, segment(1, 6)), 5)
        # The client can resend the settled suffix and append a new step.
        extension = segment(3, 6)
        extension["steps"].append(dict(dx=0, dy=-1, dz=0))
        extension["end_position"] = dict(x=0, y=-7, z=0)
        self.assertEqual(settled_walk_prefix(session, extension), 3)
        altered = segment(1, 6)
        altered["steps"][0] = dict(dx=1, dy=-1, dz=0)
        self.assertFalse(settled_walk_prefix(session, altered))
        self.assertFalse(settled_walk_prefix(session, segment(6, 6)))
        session.movement_state = object()
        self.assertFalse(settled_walk_prefix(session, segment(1, 6)))

        profile = (
            ROOT
            / "maps/owned_object_trial_profiles/huppermage-flooded-1026.configuration.json"
        )
        selected = owned_object_trials.policy(json.loads(profile.read_text()))
        key = selected["trials"][0]["id"]

        def walk(state, indices):
            cells = [[0, -i, 0] for i in indices]
            result = owned_object_trials.reduce(
                selected, state, dict(kind="movement", cells=cells)
            )
            self.assertNotIn("quest_objective", [e["kind"] for e in result["effects"]])
            return result["state"]

        saved = walk(owned_object_trials.initial_state(selected), range(7))
        progress = saved["trials"][key]["program"]
        self.assertEqual((progress["ticks"], progress["resource"]), (6, 3))
        # Old servers could disconnect after persisting Y=-1 with a Y=-6 receipt.
        interrupted = walk(saved, [1, 2])
        self.assertEqual(interrupted["trials"][key]["program"]["stage"], "declined")
        resumed = walk(interrupted, [2, 1, 0])
        retry = resumed["trials"][key]["program"]
        self.assertEqual(
            (retry["attempt"], retry["ticks"], retry["resource"]), (2, 0, 4)
        )

    def test_flooded_walk_replay_restores_the_settled_endpoint_only_for_a_short_prefix(
        self,
    ):
        from protocol_codec import decode_body
        from test_application_session import session_fixture
        from wakfu_server.application.dispatch_result import DispatchResult

        path = [dict(x=0, y=-i, z=0) for i in range(7)]
        route = Mock()
        connection = SimpleNamespace(
            owned_object_trials_active=True, settled_trial_walk=(route, path)
        )
        session = session_fixture(
            opcode=13331,
            connection=connection,
            movement_state=route,
            position=dict(path[-1]),
            character=dict(path[-1], id=7, map_id=1026, instance_id=42),
        )
        runtime = session.runtime
        runtime.decode_body = decode_body
        runtime.send = Mock()
        runtime.PLANTINGS, runtime.HARVESTS = Mock(), Mock()
        runtime.POSITIONS, runtime.STORE = Mock(), Mock()
        runtime.DUNGEON_ROOM_RUNTIME_AVAILABLE = False

        with patch("wakfu_server.environment_doors.validate_movement"):
            # The client first stops at the trigger, then repeats the rest of
            # the six steps that already consumed oxygen in the original walk.
            for start, length in ((0, 1), (1, 5)):
                session.state.body = struct.pack(
                    ">iiihB", 1, 0, -start, 0, length
                ) + bytes([7 << 5] * length)
                self.assertIs(session.dispatch_request(), DispatchResult.CONTINUE)
                self.assertEqual(
                    runtime.record.call_args.kwargs["event"],
                    "trial_walk_replay_ignored",
                )
                runtime.send.assert_called_once_with(
                    connection,
                    "world",
                    13530,
                    struct.pack(">qiihBi", 7, 0, -6, 0, 0, 1),
                )
                self.assertEqual(session.state.position, path[-1])
        self.assertEqual(route.validate.call_count, 2)
        route.commit.assert_not_called()
        runtime.POSITIONS.move.assert_not_called()
        runtime.POSITIONS.merge.assert_not_called()

    def test_crossing_the_sword_board_diagonally_is_travel_not_a_swap(self):
        selected = owned_object_trials.policy(TILE_CONFIGURATION)
        trial = next(t for t in selected["trials"] if t["kind"] == "sliding_tiles")
        initial = owned_object_trials.initial_state(selected)
        crossing = [[0, 0, 0], [0, -1, 0], [0, -2, 0]]
        crossing.extend([0, -y, -2] for y in range(3, 9))
        crossing.append([-1, -9, -2])

        def walk(state, path):
            return owned_object_trials.reduce(
                selected, state, {"kind": "movement", "cells": path}
            )

        transit = walk(initial, crossing)
        self.assertFalse(transit["changed"])
        self.assertEqual(transit["effects"], [])
        # A diagonal in a later request cancels the active attempt. It
        # neither awards the sword nor prevents a fresh legitimate attempt.
        partial = walk(initial, crossing[:-1])
        progress = partial["state"]["trials"][trial["id"]]["program"]
        self.assertEqual(progress["moves"], 2)
        cancelled = walk(partial["state"], crossing[-2:])
        result = cancelled["state"]["trials"][trial["id"]]["program"]
        self.assertEqual(result["stage"], "declined")
        self.assertEqual(result["tiles"], progress["tiles"])
        self.assertEqual([e["kind"] for e in cancelled["effects"]], ["information"])
        retry = walk(cancelled["state"], trial["program"]["solution_cells"])
        self.assertTrue(retry["state"]["trials"][trial["id"]]["complete"])
        self.assertEqual(
            [
                e["objective_id"]
                for e in retry["effects"]
                if e["kind"] == "quest_objective"
            ],
            [5622],
        )

    def test_sword_board_shows_legal_screen_directions_in_one_information_packet(self):
        actual = owned_object_trials.policy(TILE_CONFIGURATION)
        trial = next(t for t in actual["trials"] if t["kind"] == "sliding_tiles")
        route = trial["program"]["solution_cells"]

        def display(selected, path):
            result = owned_object_trials.reduce(
                selected,
                owned_object_trials.initial_state(selected),
                {"kind": "movement", "cells": path},
            )
            # The terminal message and quest objective remain separate effects.
            board = result["effects"][0]
            self.assertEqual(board["kind"], "information")
            (packet,) = owned_object_trial_effects.executor(selected)(
                None, None, None, [board]
            )
            opcode, body = packet
            self.assertEqual(
                (opcode, *struct.unpack(">hh", body[:4])), (349, 4, len(body) - 4)
            )
            return body[4:].decode("utf-8").splitlines()

        initial = display(actual, route[:1])
        self.assertEqual(
            initial,
            [
                "Move 0   You = --   Goal 01 to 15",
                "01  02  04  08    Rows go down-right",
                "05  07  03  12    Next row down-left",
                "09  06  11  10",
                "13  14  15  --",
                "Upper left 15    Upper right 10",
            ],
        )
        # Two moves to (-1,-7,-2) expose all four neighbours.
        middle = display(actual, route[:3])
        self.assertEqual(len(middle), 7)
        self.assertTrue(all(len(line) <= 40 for line in middle))
        self.assertEqual(middle[3], "09  06  --  10")
        self.assertEqual(
            middle[-2:],
            [
                "Upper left 06    Upper right 03",
                "Lower left 11    Lower right 10",
            ],
        )
        solved = display(actual, route)
        self.assertEqual(len(solved), 5)
        self.assertTrue(solved[0].startswith("Move 12 "))
        self.assertEqual(solved[-1], "13  14  15  --")
        self.assertIn("left the board", display(actual, [route[0], [0, -5, -2]])[0])
        other = display(dict(actual, map_id=1026), route[:1])
        self.assertEqual(other, ["Tiles: 1 2 4 8 / 5 7 3 12 / 9 6 11 10 / 13 14 15 _"])

    def test_trial_passages_follow_durable_progress_on_action_and_reconnect(self):
        from wakfu_server import world_scene_sync
        from wakfu_server.application import (
            owned_object_trial_dispatch as dispatch,
            owned_world_stealth_actor_dispatch,
        )

        for name, trial_id, object_id, chunk, cases in (
            (
                "huppermage-flooded-1026",
                "flooded-outward-chest-return",
                26172,
                (0, -3),
                (
                    ({}, (1, 0, 0, 1, 1)),
                    ({"program": {"stage": "chest"}}, (1, 1, 0, 1, 1)),
                    ({"program": {"stage": "return"}}, (1, 0, 0, 1, 1)),
                ),
            ),
            (
                "huppermage-infiltration-1028",
                "hoodlum-infiltration",
                26209,
                (0, -1),
                (({}, (0, 0, 0, 0, 0)), ({"complete": True}, (1, 1, 0, 0, 0))),
            ),
            (
                "frigost-workshop-537",
                "calibrate-workshop",
                18340,
                (-1, 0),
                (
                    ({"index": 2}, (0, 0, 0, 0, 0)),
                    ({"complete": True}, (1, 1, 0, 0, 0)),
                ),
            ),
            (
                "frigost-airship-540",
                "record-bridge",
                18345,
                (0, 0),
                (
                    ({"index": 1}, (0, 0, 0, 0, 0)),
                    ({"complete": True}, (1, 1, 0, 0, 0)),
                ),
            ),
        ):
            suffix = ".v2" if name == "frigost-airship-540" else ""
            config = json.loads(
                (
                    ROOT
                    / f"maps/owned_object_trial_profiles/{name}.configuration{suffix}.json"
                ).read_text()
            )
            selected = owned_object_trials.policy(config)
            character = {"map_id": selected["map_id"], "instance_id": 55}
            for progress, expected in cases:
                with self.subTest(profile=name, progress=progress):
                    durable = owned_object_trials.initial_state(selected)
                    if progress:
                        durable["trials"][trial_id] = progress
                    runtime = SimpleNamespace(STORE=MagicMock(), send_batch=Mock())
                    state = SimpleNamespace(
                        loaded=True,
                        character=character,
                        connection=SimpleNamespace(),
                        service=1,
                    )
                    session = SimpleNamespace(runtime=runtime, state=state)
                    with (
                        patch.object(dispatch, "_configuration", return_value=config),
                        patch.object(
                            owned_object_trials, "_load_state", return_value=durable
                        ),
                        patch.object(
                            owned_object_trials,
                            "snapshot",
                            return_value={"policy": selected, "state": durable},
                        ),
                        patch.object(world_scene_sync, "chunk", return_value=chunk),
                        patch.object(
                            world_scene_sync, "neighborhood", return_value={chunk}
                        ),
                        patch.object(
                            owned_world_stealth_actor_dispatch,
                            "render",
                            return_value=[],
                        ),
                    ):
                        packets = dispatch.projection(
                            None, runtime.STORE, character, selected
                        )
                        [(opcode, body)] = packets
                        self.assertEqual(opcode, 12344)
                        self.assertEqual(struct.unpack_from(">q", body)[0], object_id)
                        self.assertEqual(tuple(body[19:24]), expected)
                        self.assertTrue(dispatch.hydrate(session, chunks={chunk}))
                        runtime.send_batch.assert_called_once_with(
                            state.connection, 1, packets
                        )
                        runtime.send_batch.reset_mock()
                        self.assertTrue(dispatch.hydrate(session, chunks={(9, 9)}))
                        runtime.send_batch.assert_not_called()

    def test_private_vault_return_hydrates_only_its_pinned_free_exit(self):
        from wakfu_server.application import owned_object_trial_dispatch as dispatch

        path = (
            ROOT
            / "maps/owned_object_trial_profiles/harebourg-vault-603.configuration.json"
        )
        configuration = json.loads(path.read_text())
        topology = configuration["topology"]
        selected = owned_object_trials.policy(configuration)
        owner = dict(map_id=603, instance_id=55, x=0, y=1, z=0)
        runtime = SimpleNamespace(STORE=MagicMock(), send_batch=Mock())
        state = SimpleNamespace(
            loaded=True, character=owner, connection=SimpleNamespace(), service=1
        )
        session = SimpleNamespace(runtime=runtime, state=state)
        durable = owned_object_trials.initial_state(selected)
        with (
            patch.object(dispatch, "_configuration", return_value=configuration),
            patch.object(
                owned_object_trials,
                "snapshot",
                return_value=dict(policy=selected, state=durable),
            ),
        ):
            for progress in ({}, {"complete": True}):
                durable["trials"]["vault-chest"] = progress
                self.assertTrue(dispatch.hydrate(session, chunks={(0, 0)}))
                [(opcode, body)] = runtime.send_batch.call_args.args[2]
                self.assertEqual(
                    (opcode, struct.unpack_from(">q", body)[0]), (12344, 19457)
                )
                self.assertEqual(body[19:21], b"\x01\x01")
                runtime.send_batch.reset_mock()
            self.assertTrue(dispatch.hydrate(session, chunks={(9, 9)}))
            runtime.send_batch.assert_not_called()

        self.assertEqual(
            dispatch._return_packets(topology, dict(owner, instance_id=0), None), []
        )
        self.assertEqual(
            dispatch._return_packets(topology, dict(owner, map_id=602), None), []
        )
        changed = dict(topology["native_story_exits"][0], source_sha256="0" * 64)
        with self.assertRaisesRegex(ValueError, "exact native source"):
            dispatch._return_packets(
                dict(topology, native_story_exits=[changed]), owner, None
            )
        transfer = dict(topology, owned_quest_transfers=[dict(source_id=19457)])
        self.assertEqual(dispatch._return_packets(transfer, owner, None), [])
        selected["travel_requirements"] = {"19457": ["vault-chest"]}
        self.assertEqual(dispatch._return_packets(topology, owner, None), [])

    def test_hidden_trial_gate_projection_leaves_visible_or_public_sources_alone(self):
        from wakfu_server.application import owned_object_trial_dispatch as dispatch

        for name, instance in (
            ("huppermage-labyrinth-1027", 55),
            ("frigost-workshop-537", 0),
        ):
            config = json.loads(
                (
                    ROOT / f"maps/owned_object_trial_profiles/{name}.configuration.json"
                ).read_text()
            )
            selected = owned_object_trials.policy(config)
            with self.subTest(profile=name):
                self.assertEqual(
                    dispatch._passage_packets(
                        None,
                        None,
                        dict(map_id=selected["map_id"], instance_id=instance),
                        selected,
                        owned_object_trials.initial_state(selected),
                        chunks={(-2, -1), (-1, 0)},
                    ),
                    [],
                )

    def test_physical_trial_skips_only_unavailable_objective_prerequisites(self):
        from wakfu_server.achievements.mission_progress import (
            ObjectivePrerequisiteUnavailable,
        )

        selected = {"id": "huppermage-school-2786", "story_quest_id": 2786}
        character = {"id": 21, "account_id": 4, "instance_id": 55}
        state = {"running": [2785], "completed": []}
        effect = {"kind": "quest_objective", "quest_id": 2785, "objective_id": 5622}
        apply = owned_object_trial_effects.executor(selected)

        with (
            patch.object(
                owned_object_trial_effects.storage, "load_locked", return_value=state
            ),
            patch(
                "wakfu_server.achievements.owned_quest_encounters._advance",
                side_effect=ObjectivePrerequisiteUnavailable(
                    "prior native stage absent"
                ),
            ) as advance,
        ):
            self.assertEqual(apply(object(), object(), character, [effect]), [])
            advance.assert_called_once()

        with (
            patch.object(
                owned_object_trial_effects.storage, "load_locked", return_value=state
            ),
            patch(
                "wakfu_server.achievements.owned_quest_encounters._advance",
                side_effect=ValueError("malformed producer facts"),
            ),
        ):
            with self.assertRaisesRegex(ValueError, "malformed producer facts"):
                apply(object(), object(), character, [effect])

    def test_tile_and_resource_programs_accept_only_native_paths_and_complete_once(
        self,
    ):
        tile = {
            "schema": "owned-world-tile-trial-v1",
            "cells": [[10, 10, 0], [11, 10, 0], [10, 11, 0], [11, 11, 0]],
            "edges": [[1, 0], [1, 3], [0, 2], [2, 3]],
            "initial": [1, 0, 2, 3],
            "goal": [0, 1, 2, 3],
            "evidence": "Synthetic unit board for the finite edge/permutation contract.",
        }
        resource = deepcopy(RESOURCE_COURSE)
        native_chest = resource["native_authority"]["chest_source"]
        source_id = native_chest["id"]
        self.assertEqual(source_id, 26172)
        source = {
            "id": source_id,
            "position": [
                int(native_chest["x"]),
                int(native_chest["y"]),
                int(native_chest["z"]),
            ],
            "descriptor_id": native_chest["descriptor_id"],
            "action": 0,
            "duration_ms": 0,
            "payload_sha256": resource["native_authority"]["chest_payload_sha256"],
            "approaches": [resource["chest_cells"][0]],
        }
        selected = {
            "schema": owned_object_trials.SCHEMA,
            "id": "synthetic-school-world-programs",
            "map_id": resource["map_id"],
            "maximum_members": 1,
            "sources": [source],
            "trials": [
                {
                    "id": "tiles",
                    "kind": "sliding_tiles",
                    "requires": [],
                    "sources": [],
                    "program": tile,
                    "effects": {
                        "begin": [],
                        "success": ["tile-complete"],
                        "failure": ["tile-declined"],
                    },
                },
                {
                    "id": "course",
                    "kind": "resource_course",
                    "requires": [],
                    "sources": [source_id],
                    "program": resource,
                    "effects": {
                        "begin": [],
                        "success": ["course-complete"],
                        "failure": ["course-failed"],
                    },
                },
            ],
        }
        config = {"topology": {"owned_object_trials": selected}}
        self.assertIs(owned_object_trials.policy(config), selected)

        # The exact source is part of the resource-course declaration. Omitting
        # or substituting the authentic chest identity cannot qualify the trial.
        missing_source = deepcopy(config)
        missing_source["topology"]["owned_object_trials"]["sources"] = []
        with self.assertRaisesRegex(ValueError, "original qualified chest"):
            owned_object_trials.policy(missing_source)

        # A tile move must use both the durable empty cell and a declared edge.
        tile_state = owned_object_trials.initial_state(selected)
        tile_start = tile["cells"][1]
        unchanged = deepcopy(tile_state)
        with self.assertRaisesRegex(ValueError, "qualified adjacent swap"):
            owned_world_tile_trial.advance(
                tile,
                owned_world_tile_trial.begin(tile, tile_start, attempt=1),
                {"kind": "move", "from": tile_start, "to": tile["cells"][2]},
            )
        self.assertEqual(tile_state, unchanged)
        solved = owned_object_trials.reduce(
            selected,
            tile_state,
            {"kind": "movement", "cells": [tile_start, tile["cells"][0]]},
        )
        self.assertEqual(
            solved["state"]["trials"]["tiles"]["program"]["tiles"], tile["goal"]
        )
        self.assertEqual(
            solved["state"]["trials"]["tiles"]["program"]["stage"], "success"
        )
        tile_replay = owned_object_trials.reduce(
            selected,
            solved["state"],
            {"kind": "movement", "cells": [tile_start, tile["cells"][0]]},
        )
        self.assertFalse(tile_replay["changed"])

        # Leaving the declared board declines that attempt without satisfying
        # the goal. The reducer does not mutate the caller's saved state.
        declined = owned_object_trials.reduce(
            selected,
            tile_state,
            {"kind": "movement", "cells": [tile_start, [99, 99, 0]]},
        )
        self.assertEqual(
            declined["state"]["trials"]["tiles"]["program"]["stage"], "declined"
        )
        self.assertEqual(tile_state, unchanged)

        # Run the declared manual route through the generic reducer. It must
        # reach the real far-side chest before opening it; the chest does not
        # itself skip the return course or complete the trial.
        state = owned_object_trials.initial_state(selected)
        route = resource["reviewed_reconstruction"]["manual_route"]
        begun = owned_object_trials.reduce(
            selected, state, {"kind": "movement", "cells": [route[0]]}
        )
        state = begun["state"]
        self.assertEqual(state["trials"]["course"]["program"]["stage"], "outward")
        with self.assertRaisesRegex(ValueError, "outward course completion"):
            owned_object_trials.reduce(
                selected, state, {"kind": "interact", "source_id": source_id}
            )

        refill_branches = set()
        for origin, destination in zip(route, route[1:]):
            before = state["trials"]["course"]["program"]["resource"]
            moved = owned_object_trials.reduce(
                selected,
                state,
                {"kind": "movement", "cells": [origin, destination]},
            )
            state = moved["state"]
            program = state["trials"]["course"]["program"]
            if destination in resource["bubbles"]:
                branch = (
                    "below" if before < resource["refill_threshold"] else "at_or_above"
                )
                refill_branches.add(branch)
                refill = (
                    resource["refill_below"]
                    if branch == "below"
                    else resource["refill_at_or_above"]
                )
                self.assertEqual(
                    program["resource"],
                    min(resource["capacity"], before + refill) - resource["decrement"],
                )
        self.assertEqual(refill_branches, {"below", "at_or_above"})
        self.assertEqual(state["trials"]["course"]["program"]["stage"], "chest")
        self.assertFalse(state["trials"]["course"].get("complete", False))

        # Once outward travel reaches the chest floor, ordinary accepted
        # movement may continue. It must update the saved pose without
        # advancing the course, spending resource, or granting its objective.
        far_side = list(route[-1])
        away_cell = list(route[-2])
        resource_at_chest = state["trials"]["course"]["program"]["resource"]
        away = owned_object_trials.reduce(
            selected,
            state,
            {"kind": "movement", "cells": [far_side, away_cell]},
        )
        state = away["state"]
        away_program = state["trials"]["course"]["program"]
        self.assertEqual(away_program["position"], away_cell)
        self.assertEqual(away_program["resource"], resource_at_chest)
        self.assertEqual(away_program["stage"], "chest")
        self.assertFalse(
            any(effect.get("objective_id") == 5632 for effect in away["effects"])
        )
        back = owned_object_trials.reduce(
            selected,
            state,
            {"kind": "movement", "cells": [away_cell, far_side]},
        )
        state = back["state"]
        back_program = state["trials"]["course"]["program"]
        self.assertEqual(back_program["position"], far_side)
        self.assertEqual(back_program["resource"], resource_at_chest)
        self.assertEqual(back_program["stage"], "chest")
        self.assertFalse(
            any(effect.get("objective_id") == 5632 for effect in back["effects"])
        )

        wrong_chest = owned_object_trials.reduce(
            selected, state, {"kind": "interact", "source_id": source_id + 1}
        )
        self.assertFalse(wrong_chest["changed"])
        opened = owned_object_trials.reduce(
            selected, state, {"kind": "interact", "source_id": source_id}
        )
        state = opened["state"]
        self.assertEqual(state["trials"]["course"]["program"]["stage"], "return")
        self.assertFalse(state["trials"]["course"].get("complete", False))
        for origin, destination in zip(route[::-1], route[-2::-1]):
            moved = owned_object_trials.reduce(
                selected,
                state,
                {"kind": "movement", "cells": [origin, destination]},
            )
            state = moved["state"]
        self.assertEqual(state["trials"]["course"]["program"]["stage"], "success")
        self.assertTrue(state["trials"]["course"]["complete"])
        replay = owned_object_trials.reduce(
            selected,
            state,
            {"kind": "interact", "source_id": source_id},
        )
        self.assertFalse(replay["changed"])

        # A zero-resource course fails on its first real move rather than
        # awarding a chest completion.
        exhausted = deepcopy(resource)
        exhausted["initial"] = 1
        failing = owned_world_resource_trial.begin(exhausted, exhausted["start"])
        failed = owned_world_resource_trial.advance(
            exhausted,
            failing,
            {"kind": "move", "from": exhausted["start"], "to": [0, -1, 0]},
        )
        self.assertEqual(failed["state"]["resource"], 0)
        self.assertEqual(failed["state"]["stage"], "failed")
        self.assertNotIn("success", failed["events"])

        # The checked-in School1025 board is bound to actual native exploration
        # cells and edges. Exercise its source-pinned empty tile, all 12 accepted
        # movement edges, and native26175 checkpoint from the same policy.
        actual = owned_object_trials.policy(TILE_CONFIGURATION)
        self.assertEqual(
            (actual["id"], actual["map_id"]), ("huppermage-tiles-1025", 1025)
        )
        actual_tile = next(
            trial for trial in actual["trials"] if trial["kind"] == "sliding_tiles"
        )
        checkpoint = next(
            trial for trial in actual["trials"] if trial["kind"] == "zone_checkpoint"
        )
        exploration = TILE_CONFIGURATION["topology"]["exploration_geometry"]
        floor = {tuple(point) for point in exploration["cells"]}
        walking_edges = {(tuple(a), tuple(b)) for a, b in exploration["edges"]}
        program = actual_tile["program"]
        board = list(map(tuple, program["cells"]))
        self.assertEqual(len(board), 16)
        self.assertTrue(set(board) <= floor)
        self.assertTrue(
            {(board[origin], board[target]) for origin, target in program["edges"]}
            <= walking_edges
        )
        solution = list(map(tuple, program["solution_cells"]))
        self.assertEqual(len(solution) - 1, 12)
        solution_edges = {(board[a], board[b]) for a, b in program["edges"]}
        self.assertTrue(set(zip(solution, solution[1:])) <= solution_edges)

        # A character can first enter the accepted movement stream on the
        # native edge immediately before the original blank tile. That starts
        # the board at the real empty cell without inventing a swap/objective.
        prefix_edge = ((0, -5, -2), (0, -6, -2))
        self.assertIn(prefix_edge, walking_edges)
        self.assertEqual(board[program["initial"].index(0)], prefix_edge[1])
        entry_state = owned_object_trials.initial_state(actual)
        entered = owned_object_trials.reduce(
            actual,
            entry_state,
            {"kind": "movement", "cells": [list(prefix_edge[0]), list(prefix_edge[1])]},
        )
        entry_program = entered["state"]["trials"][actual_tile["id"]]["program"]
        self.assertTrue(entered["changed"])
        self.assertEqual(entry_program["tiles"], program["initial"])
        self.assertEqual(entry_program["moves"], 0)
        self.assertEqual(entry_program["stage"], "active")
        self.assertTrue(
            any(effect["kind"] == "information" for effect in entered["effects"])
        )
        self.assertNotIn(
            {"kind": "quest_objective", "quest_id": 2785, "objective_id": 5622},
            entered["effects"],
        )

        zone_cells = {tuple(point) for point in checkpoint["destination_cells"]}
        self.assertEqual(checkpoint["destination_zone_ids"], [26175])
        self.assertTrue(zone_cells <= floor)
        zone_edge = next(
            (a, b) for a, b in sorted(walking_edges) if b in zone_cells and a in floor
        )
        checkpoint_state = owned_object_trials.initial_state(actual)
        ignored_endpoint = owned_object_trials.reduce(
            actual,
            checkpoint_state,
            {"kind": "movement", "cells": [list(zone_edge[1])]},
        )
        self.assertFalse(ignored_endpoint["changed"])
        accepted_checkpoint = owned_object_trials.reduce(
            actual,
            checkpoint_state,
            {"kind": "movement", "cells": [list(zone_edge[0]), list(zone_edge[1])]},
        )
        self.assertIn(
            {"kind": "quest_objective", "quest_id": 2786, "objective_id": 5625},
            accepted_checkpoint["effects"],
        )

        actual_state = owned_object_trials.initial_state(actual)
        started = owned_object_trials.reduce(
            actual,
            actual_state,
            {"kind": "movement", "cells": [list(solution[0])]},
        )
        actual_state = started["state"]
        self.assertIn(
            {"kind": "scenario_event", "scenario": 2072, "event": 16432},
            started["effects"],
        )
        for index, (origin, target_cell) in enumerate(zip(solution, solution[1:]), 1):
            moved = owned_object_trials.reduce(
                actual,
                actual_state,
                {"kind": "movement", "cells": [list(origin), list(target_cell)]},
            )
            actual_state = moved["state"]
            self.assertTrue(moved["changed"])
            complete_now = (
                actual_state["trials"][actual_tile["id"]]["program"]["stage"]
                == "success"
            )
            self.assertEqual(complete_now, index == 12)
        self.assertIn(
            {"kind": "quest_objective", "quest_id": 2785, "objective_id": 5622},
            moved["effects"],
        )
        self.assertTrue(actual_state["trials"][actual_tile["id"]]["complete"])
