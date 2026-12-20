"""Exploration clicks approach actors through directed native map terrain."""

import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from protocol_codec import decode_body
from wakfu_server.actor_approach import (
    ApproachUnavailable,
    approach_path,
    movement_request,
    combat_approach,
)
from wakfu_server.combat_geometry import prepare_geometry
from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session_actor_approach import ActorApproachMixin
from wakfu_server.application.session_dispatch import SessionDispatchMixin
from wakfu_server import npc_approach_target


def graph(cells, edges):
    return prepare_geometry(dict(map_id=527, cells=cells, edges=edges))


def corridor(length):
    cells = [(x, 0, 0) for x in range(length)]
    return graph(cells, [(a, b) for a, b in zip(cells, cells[1:])])


class ActorApproachPathTests(unittest.TestCase):
    def test_far_actor_routes_to_first_accepted_cell(self):
        path = approach_path(corridor(8), (0, 0, 0), lambda cell: cell[0] >= 6)
        self.assertEqual(path, tuple((x, 0, 0) for x in range(7)))
        request = decode_body("out", 13331, movement_request(path))
        self.assertEqual(request["mode"], "WALK")
        self.assertEqual(request["end_position"], dict(x=6, y=0, z=0))

    def test_wall_is_not_replaced_by_geometric_adjacency(self):
        terrain = graph([(0, 0, 0), (1, 0, 0)], [])
        with self.assertRaisesRegex(ValueError, "camino"):
            approach_path(terrain, (0, 0, 0), lambda cell: cell == (1, 0, 0))

    def test_arpagone_can_be_reached_from_hullcatz_landing(self):
        from wakfu_server import quest_npc

        placement = next(
            item
            for item in quest_npc._reviewed_source()["placements"]
            if item["row"]["actor_id"] == -2251799933789917
        )
        row = placement["row"]
        landing, east_floor, marker = (0, -2, 0), (0, -1, 0), (-1, -1, 0)
        terrain = prepare_geometry(
            dict(
                map_id=1201,
                cells=[landing, east_floor, marker],
                edges=[(landing, east_floor), (east_floor, landing)],
            )
        )
        self.assertEqual(tuple(row[axis] for axis in "xyz"), marker)
        goals = npc_approach_target.approach_cells(terrain, row)
        with self.assertRaises(ApproachUnavailable):
            approach_path(terrain, landing, goals.__contains__)

        contact = dict(row, **placement["interaction_anchor"])
        goals = npc_approach_target.approach_cells(terrain, contact)
        self.assertEqual(
            approach_path(terrain, landing, goals.__contains__), (landing,)
        )
        character = dict(row, **dict(zip("xyz", landing)))
        self.assertTrue(quest_npc._nearby_placement(character, row, placement))

    def test_chillberg_can_be_reached_from_frigost_dock_and_pirate_return(self):
        from wakfu_server import quest_npc
        from wakfu_server.npc_interaction_anchors import interaction_anchor

        placement = next(
            item
            for item in quest_npc._reviewed_source()["placements"]
            if item["row"]["actor_id"] == -2251799934991108
        )
        row = placement["row"]
        center = (6, -8, 5)
        terrain, exact = npc_approach_target.exploration_geometry(504)
        self.assertTrue(exact)
        self.assertEqual(tuple(row[axis] for axis in "xyz"), center)
        self.assertFalse(terrain.incoming.get(center))
        goals = npc_approach_target.exploration_approach_cells(terrain, row)
        for start in ((4, 2, 9), (25, -63, 9), (51, -7, 0)):
            path = approach_path(terrain, start, goals.__contains__)
            self.assertNotIn(center, path)
            character = dict(row, **dict(zip("xyz", path[-1])))
            self.assertTrue(quest_npc._nearby_placement(character, row, placement))
        self.assertIn((5, -8, 5), goals)
        self.assertIsNone(interaction_anchor(dict(row, instance_id=1)))
        self.assertIsNone(interaction_anchor(dict(row, x=7)))

    def test_madrague_gnat_uses_the_public_courtyard_below_his_marker(self):
        from wakfu_server import npc_world
        from wakfu_server.achievements import madrague_dialogue as madrague
        from wakfu_server.npc_interaction_anchors import interaction_anchor

        row = madrague.PLACEMENT
        center = (-9, 3, 3)
        floor = (-9, 1, 0)
        terrain, exact = npc_approach_target.exploration_geometry(527)
        self.assertTrue(exact)
        self.assertFalse(terrain.incoming.get(center))
        goals = npc_approach_target.exploration_approach_cells(terrain, row)
        self.assertIn(floor, goals)
        for start in ((-22, 2, 0), (-5, 3, 0)):
            path = approach_path(terrain, start, goals.__contains__)
            self.assertNotIn(center, path)
            character = dict(row, **dict(zip("xyz", path[-1])))
            self.assertTrue(npc_world.nearby(character, row))
            self.assertFalse(npc_world.nearby(dict(character, z=26), row))
            self.assertFalse(npc_world.nearby(dict(character, instance_id=1), row))
        self.assertFalse(npc_world.nearby(dict(row, x=-4, z=0), row))
        self.assertIsNone(interaction_anchor(dict(row, instance_id=1)))
        self.assertIsNone(interaction_anchor(dict(row, x=-8)))

    def test_real_detour_and_directed_edges(self):
        cells = [(0, 0, 0), (0, 1, 0), (1, 1, 0), (2, 1, 0), (2, 0, 0)]
        terrain = graph(cells, list(zip(cells, cells[1:])))
        self.assertEqual(
            approach_path(terrain, cells[0], lambda cell: cell == cells[-1]),
            tuple(cells),
        )
        with self.assertRaises(ValueError):
            approach_path(terrain, cells[-1], lambda cell: cell == cells[0])

    def test_same_cell_npc_stays_and_blocked_enemy_cell_can_be_exited(self):
        start, end = (0, 0, 0), (1, 0, 0)
        terrain = corridor(2)
        self.assertEqual(
            approach_path(terrain, start, lambda cell: cell == start), (start,)
        )
        self.assertEqual(
            approach_path(terrain, start, lambda cell: cell == end, blocked=[start]),
            (start, end),
        )
        with self.assertRaises(ValueError):
            approach_path(terrain, start, lambda cell: cell == end, blocked=[end])

    def test_signed_heights_roundtrip_and_unencodable_steps_are_rejected(self):
        path = ((0, 0, -3), (1, 0, 12), (1, 1, -4))
        terrain = graph(path, list(zip(path, path[1:])))
        result = approach_path(terrain, path[0], lambda cell: cell == path[-1])
        request = decode_body("out", 13331, movement_request(result))
        self.assertEqual([step["dz"] for step in request["steps"]], [15, -16])
        self.assertEqual(request["end_position"], dict(x=1, y=1, z=-4))
        invalid = ((0, 0, 0), (1, 0, 16))
        with self.assertRaises(ValueError):
            approach_path(
                graph(invalid, [invalid]), invalid[0], lambda cell: cell == invalid[1]
            )
        with self.assertRaises(ValueError):
            movement_request(invalid)

    def test_native_step_limit_and_invalid_movement_paths(self):
        terrain = corridor(257)
        self.assertEqual(
            len(approach_path(terrain, (0, 0, 0), lambda cell: cell[0] == 255)), 256
        )
        with self.assertRaises(ValueError):
            approach_path(terrain, (0, 0, 0), lambda cell: cell[0] == 256)
        for path in (
            (),
            ((0, 0, 0),),
            ((0, 0, 0), (2, 0, 0)),
            tuple((x, 0, 0) for x in range(257)),
        ):
            with self.subTest(path_length=len(path)), self.assertRaises(ValueError):
                movement_request(path)
        with self.assertRaises(ValueError):
            approach_path(terrain, (-1, 0, 0), lambda cell: True)


class CombatClickApproachTests(unittest.TestCase):
    def test_owned_nest_attack_filters_only_final_goal_not_native_walk_graph(self):
        import json
        from pathlib import Path

        from wakfu_server import dungeon_runtime
        from wakfu_server.combat_geometry import published_geometry
        from wakfu_server.combat_walk_surface_policy import (
            ordinary_owned_attack_goal_filter,
        )

        configuration = json.loads(
            (
                Path(__file__).parents[1]
                / "wakfu_server/maps/owned_story_profiles/astrub-nest-728.configuration.json"
            ).read_text()
        )
        base = prepare_geometry(published_geometry(728))
        room = configuration["topology"]["rooms"][1]
        room_cells = {tuple(cell) for cell in room["cells"]}
        edges = {
            edge
            for edge in base.edges
            if edge[0] in room_cells and edge[1] in room_cells
        }
        terrain = prepare_geometry(
            dict(map_id=728, cells=sorted(room_cells), edges=sorted(edges))
        )
        original_edges = set(terrain.edges)
        member = dict(id=-125, ref=125, x=0, y=19, z=0)
        profiles = dict(
            npc_profiles={"125": dict(physical_radius=0)}, default_actor_radius=0
        )
        goals, blocked = combat_approach(terrain, [member], -125, profiles)
        forbidden = (0, 20, 0)
        self.assertIn(forbidden, goals)

        query = Mock()
        query.fetchone.return_value = dict(
            current_room=2, asset_map_id=728, group_id=77
        )
        db = Mock()
        db.execute.return_value = query
        character = dict(map_id=728, instance_id=91, x=1, y=20, z=0)
        group_key = (728, 91, 77)
        with (
            patch.object(
                dungeon_runtime,
                "configuration_for_instance",
                return_value=(None, configuration),
            ),
            patch.object(dungeon_runtime, "combat_room_scene", return_value=None),
        ):
            allowed = ordinary_owned_attack_goal_filter(
                db, character, group_key, [member], 0
            )
            self.assertIsNotNone(allowed)
            self.assertFalse(allowed(forbidden))
            self.assertTrue(allowed((0, 18, 0)))
            filtered, _ = combat_approach(
                terrain,
                [member],
                -125,
                profiles,
                final_cell_allowed=allowed,
            )

            # A full body keeps its existing goal policy, and authored scene
            # geometry is not filtered by the ordinary point-placement rule.
            self.assertIsNone(
                ordinary_owned_attack_goal_filter(db, character, group_key, [member], 1)
            )
            with patch.object(
                dungeon_runtime,
                "combat_room_scene",
                return_value={"native": "authored-scene"},
            ):
                self.assertIsNone(
                    ordinary_owned_attack_goal_filter(
                        db, character, group_key, [member], 0
                    )
                )

        self.assertNotIn(forbidden, filtered)
        self.assertEqual(set(terrain.edges), original_edges)
        path = approach_path(
            terrain, (1, 20, 0), filtered.__contains__, blocked=blocked
        )
        self.assertIn(path[-1], filtered)
        self.assertNotEqual(path[-1], forbidden)

    def test_far_wall_and_shared_cell_use_the_admission_approach_policy(self):
        cells = [(x, 0, 0) for x in range(7)]
        edges = [(a, b) for a, b in zip(cells, cells[1:])]
        terrain = graph(cells, edges + [(b, a) for a, b in edges])
        member = dict(id=-7, ref=1, x=3, y=0, z=0)
        profiles = dict(
            npc_profiles={"1": dict(physical_radius=0)}, default_actor_radius=0
        )
        goals, blocked = combat_approach(terrain, [member], -7, profiles)
        self.assertEqual(goals, {(2, 0, 0), (4, 0, 0)})
        self.assertEqual(blocked, {(3, 0, 0)})
        for start in ((0, 0, 0), (3, 0, 0)):
            with self.subTest(start=start):
                path = approach_path(
                    terrain, start, goals.__contains__, blocked=blocked
                )
                self.assertIn(path[-1], goals)
                self.assertNotIn(path[-1], blocked)
                self.assertNotIn((3, 0, 0), path[1:])
        wall = graph(
            cells,
            [(a, b) for a, b in terrain.edges if {a, b} != {(2, 0, 0), (3, 0, 0)}],
        )
        goals, blocked = combat_approach(wall, [member], -7, profiles)
        self.assertNotIn((2, 0, 0), goals)
        with self.assertRaises(ValueError):
            approach_path(wall, (0, 0, 0), goals.__contains__, blocked=blocked)

    def test_platform_drop_walks_to_the_lower_combat_floor_before_attack(self):
        upper, lower, near, target = (0, 0, 3), (0, 1, 0), (1, 1, 0), (1, 0, 0)
        terrain = graph(
            [upper, lower, near, target],
            [
                (upper, target),
                (upper, lower),
                (lower, near),
                (near, lower),
                (near, target),
                (target, near),
            ],
        )
        profiles = dict(
            npc_profiles={"1": dict(physical_radius=0)}, default_actor_radius=0
        )
        member = dict(id=-7, ref=1, x=target[0], y=target[1], z=target[2])
        goals, blocked = combat_approach(terrain, [member], -7, profiles)
        self.assertNotIn(upper, goals)
        path = approach_path(terrain, upper, goals.__contains__, blocked=blocked)
        self.assertEqual(path, (upper, lower, near))
        request = decode_body("out", 13331, movement_request(path))
        self.assertEqual([step["dz"] for step in request["steps"]], [-3, 0])
        self.assertEqual(request["end_position"], dict(x=1, y=1, z=0))
        self.assertNotIn(target, path)

    def test_platform_without_free_descent_does_not_attack_through_the_drop(self):
        upper, lower, near, target = (0, 0, 3), (0, 1, 0), (1, 1, 0), (1, 0, 0)
        terrain = graph(
            [upper, lower, near, target],
            [
                (upper, target),
                (lower, near),
                (near, lower),
                (near, target),
                (target, near),
            ],
        )
        profiles = dict(
            npc_profiles={"1": dict(physical_radius=0)}, default_actor_radius=0
        )
        member = dict(id=-7, ref=1, x=target[0], y=target[1], z=target[2])
        goals, blocked = combat_approach(terrain, [member], -7, profiles)
        self.assertNotIn(upper, goals)
        with self.assertRaisesRegex(ValueError, "camino"):
            approach_path(terrain, upper, goals.__contains__, blocked=blocked)

    def test_platform_still_descends_when_a_return_path_connects_both_levels(self):
        upper, lower, near, target = (0, 0, 3), (0, 1, 0), (1, 1, 0), (1, 0, 0)
        terrain = graph(
            [upper, lower, near, target],
            [
                (upper, target),
                (upper, lower),
                (lower, upper),
                (lower, near),
                (near, lower),
                (near, target),
                (target, near),
            ],
        )
        profiles = dict(
            npc_profiles={"1": dict(physical_radius=0)}, default_actor_radius=0
        )
        member = dict(id=-7, ref=1, x=target[0], y=target[1], z=target[2])
        goals, blocked = combat_approach(terrain, [member], -7, profiles)
        self.assertNotIn(upper, goals)
        self.assertEqual(
            approach_path(terrain, upper, goals.__contains__, blocked=blocked),
            (upper, lower, near),
        )

    def test_large_monster_body_cannot_be_an_attack_destination(self):
        cells = [(x, 0, 0) for x in range(7)]
        edges = [(a, b) for a, b in zip(cells, cells[1:])]
        terrain = graph(cells, edges + [(b, a) for a, b in edges])
        profiles = dict(
            npc_profiles={"1": dict(physical_radius=1)}, default_actor_radius=0
        )
        goals, blocked = combat_approach(
            terrain, [dict(id=-7, ref=1, x=3, y=0, z=0)], -7, profiles
        )
        self.assertEqual(blocked, {(2, 0, 0), (3, 0, 0), (4, 0, 0)})
        self.assertEqual(goals, {(1, 0, 0), (5, 0, 0)})


class ActorApproachSessionTests(unittest.TestCase):
    def session(self):
        session = ActorApproachMixin()
        session.state = SimpleNamespace(
            character=dict(id=7, map_id=527, instance_id=0, x=0, y=0, z=0),
            loaded=True,
            fight=None,
            spectator_session=None,
            generation="lease",
            opcode=13222,
            body=b"original",
            connection=object(),
            service="world",
            pending_actor_approach=None,
        )
        session.runtime = SimpleNamespace(
            send=Mock(), wire=SimpleNamespace(movement_path=Mock(return_value=b"relay"))
        )
        session.dispatch_request = Mock()
        session.prepare_request = Mock(return_value=DispatchResult.FALLTHROUGH)
        session.handle_world_movement = Mock(return_value=DispatchResult.FALLTHROUGH)
        return session

    def pending(self, session):
        return dict(
            generation="lease",
            identity=(7, 527, 0),
            position=(0, 0, 0),
            opcode=13222,
            body=b"click",
            due=10,
        )

    def test_approach_reuses_validator_echoes_owner_and_restores_request(self):
        session = self.session()
        path = ((0, 0, 0), (1, 0, 0))
        with (
            patch(
                "wakfu_server.combat_geometry.published_geometry",
                return_value=graph(path, [path]),
            ) as published,
            patch(
                "wakfu_server.application.session_actor_approach.time.monotonic",
                return_value=5,
            ),
        ):
            self.assertTrue(session.approach_actor(lambda cell: cell == path[-1]))
        published.assert_called_once_with(527)
        session.handle_world_movement.assert_called_once_with(automated_approach=True)
        session.runtime.send.assert_called_once_with(
            session.state.connection, "world", 13852, b"relay"
        )
        self.assertEqual(
            (session.state.opcode, session.state.body), (13222, b"original")
        )
        self.assertEqual(session.state.pending_actor_approach["position"], path[-1])

    def test_unreachable_attack_falls_through_without_movement_or_pending_action(self):
        target = (1, 0, 0)
        for start in ((0, 0, 0), (9, 9, 0)):
            with self.subTest(start=start):
                session = self.session()
                session.state.opcode = 13130
                session.state.character.update(dict(zip(("x", "y", "z"), start)))
                disconnected = graph([(0, 0, 0), target], [])
                self.assertFalse(
                    session.approach_actor(
                        target.__eq__,
                        geometry=disconnected,
                        allow_unreachable=True,
                    )
                )
                session.handle_world_movement.assert_not_called()
                session.runtime.send.assert_not_called()
                self.assertIsNone(session.state.pending_actor_approach)
                self.assertEqual(
                    (session.state.opcode, session.state.body), (13130, b"original")
                )

    def test_unreachable_npc_keeps_strict_approach_failure(self):
        session = self.session()
        target = (1, 0, 0)
        with self.assertRaises(ApproachUnavailable):
            session.approach_actor(
                target.__eq__,
                geometry=graph([(0, 0, 0), target], []),
            )
        session.handle_world_movement.assert_not_called()
        session.runtime.send.assert_not_called()
        self.assertIsNone(session.state.pending_actor_approach)

    def test_attack_fallback_still_walks_when_a_real_path_exists(self):
        session = self.session()
        session.state.opcode = 13130
        target = (1, 0, 0)
        self.assertTrue(
            session.approach_actor(
                target.__eq__,
                geometry=corridor(2),
                allow_unreachable=True,
            )
        )
        session.handle_world_movement.assert_called_once_with(automated_approach=True)
        session.runtime.send.assert_called_once_with(
            session.state.connection, "world", 13852, b"relay"
        )
        self.assertEqual(session.state.pending_actor_approach["position"], target)
        self.assertEqual(session.state.pending_actor_approach["opcode"], 13130)

    def test_public_attack_follows_one_validated_walk_and_never_chains_a_pursuit(self):
        from wakfu_server.combat_group_store import PersistentGroups

        groups = PersistentGroups(None)
        key = (527, 0, 1135)
        terrain = corridor(40)
        for steps, arrival in ((7, 7), (36, 36), (36, 39)):
            with (
                self.subTest(steps=steps, arrival=arrival),
                patch(
                    "wakfu_server.application.session_actor_approach.time.monotonic",
                    return_value=5,
                ) as clock,
            ):
                session = self.session()
                session.state.opcode = 13130
                self.assertTrue(
                    session.approach_actor(
                        (steps, 0, 0).__eq__,
                        geometry=terrain,
                        allow_unreachable=True,
                        approach_pause=groups.pause_wander(key),
                    )
                )
                self.assertEqual(
                    session.state.pending_actor_approach["position"], (steps, 0, 0)
                )
                session.state.character["x"] = steps

                def revalidate():
                    self.assertEqual(session.state.resuming_attack_group, key)
                    return session.approach_actor(
                        (arrival, 0, 0).__eq__,
                        geometry=terrain,
                        allow_unreachable=True,
                        approach_pause=groups.pause_wander(key),
                    )

                session.dispatch_request.side_effect = revalidate
                clock.return_value += steps * 0.5 + 1
                if steps == arrival:
                    session.resume_actor_approach()
                else:
                    with self.assertRaisesRegex(ApproachUnavailable, "group moved"):
                        session.resume_actor_approach()
                session.dispatch_request.assert_called_once()
                session.handle_world_movement.assert_called_once_with(
                    automated_approach=True
                )
                self.assertEqual(session.runtime.send.call_count, 1)
                self.assertIsNone(session.state.pending_actor_approach)
                self.assertIsNone(session.state.resuming_attack_group)

    def test_attack_fallback_does_not_hide_other_planner_value_errors(self):
        session = self.session()

        def accepts(cell):
            if cell == (0, 0, 0):
                return False
            raise ValueError("Invalid interaction authority")

        with self.assertRaisesRegex(ValueError, "Invalid interaction authority"):
            session.approach_actor(
                accepts, geometry=corridor(2), allow_unreachable=True
            )
        session.handle_world_movement.assert_not_called()
        session.runtime.send.assert_not_called()
        self.assertIsNone(session.state.pending_actor_approach)

    def test_rejected_movement_does_not_echo_or_queue_interaction(self):
        session = self.session()
        session.handle_world_movement.return_value = DispatchResult.CONTINUE
        path = ((0, 0, 0), (1, 0, 0))
        with patch(
            "wakfu_server.combat_geometry.published_geometry",
            return_value=graph(path, [path]),
        ) as published:
            self.assertTrue(session.approach_actor(lambda cell: cell == path[-1]))
        published.assert_called_once_with(527)
        session.runtime.send.assert_not_called()
        self.assertIsNone(session.state.pending_actor_approach)

    def test_resume_waits_then_dispatches_once_and_restores_current_request(self):
        session = self.session()
        session.state.pending_actor_approach = self.pending(session)
        seen = []
        session.dispatch_request.side_effect = lambda: seen.append(
            (session.state.opcode, session.state.body)
        )
        with patch(
            "wakfu_server.application.session_actor_approach.time.monotonic",
            return_value=9,
        ):
            session.resume_actor_approach()
        session.dispatch_request.assert_not_called()
        with patch(
            "wakfu_server.application.session_actor_approach.time.monotonic",
            return_value=10,
        ):
            session.resume_actor_approach()
            session.resume_actor_approach()
        self.assertEqual(seen, [(13222, b"click")])
        self.assertEqual(
            (session.state.opcode, session.state.body), (13222, b"original")
        )
        self.assertIsNone(session.state.pending_actor_approach)

    def test_replaced_actor_scene_position_or_combat_cancels_arrival(self):
        changes = [dict(id=8), dict(map_id=528), dict(instance_id=1), dict(x=1)]
        for change in changes:
            session = self.session()
            session.state.pending_actor_approach = self.pending(session)
            session.state.character.update(change)
            with (
                self.subTest(change=change),
                patch(
                    "wakfu_server.application.session_actor_approach.time.monotonic",
                    return_value=11,
                ),
            ):
                session.resume_actor_approach()
                session.dispatch_request.assert_not_called()
                self.assertIsNone(session.state.pending_actor_approach)
        for field in ("fight", "spectator_session"):
            session = self.session()
            session.state.pending_actor_approach = self.pending(session)
            setattr(session.state, field, object())
            with (
                self.subTest(field=field),
                patch(
                    "wakfu_server.application.session_actor_approach.time.monotonic",
                    return_value=11,
                ),
            ):
                session.resume_actor_approach()
                session.dispatch_request.assert_not_called()


class ActorApproachCancellationTests(unittest.TestCase):
    def test_manual_movement_cancels_pending_but_checkpoints_preserve_it(self):
        session = SessionDispatchMixin()
        session.runtime = SimpleNamespace(
            COMBAT_TEST=False, record=Mock(), GUILD_REQUEST_OPCODES=()
        )
        session.state = SimpleNamespace(
            opcode=13331,
            loaded=True,
            service="world",
            pending_actor_approach=object(),
            fight=None,
            artifact_action_request=False,
            ranch_session=None,
        )
        session.handle_world_movement = Mock(return_value=DispatchResult.FALLTHROUGH)
        session.handle_position_save = Mock(return_value=DispatchResult.FALLTHROUGH)
        session.handle_position_checkpoint = Mock(
            return_value=DispatchResult.FALLTHROUGH
        )
        session.dispatch_request()
        self.assertIsNone(session.state.pending_actor_approach)
        session.handle_world_movement.assert_called_once_with()
        for opcode in (13932, 12239):
            pending = object()
            session.state.opcode = opcode
            session.state.pending_actor_approach = pending
            session.dispatch_request()
            self.assertIs(session.state.pending_actor_approach, pending)

    def test_replaced_lease_and_rejected_prepare_do_not_dispatch(self):
        fixtures = ActorApproachSessionTests()
        for generation, preparation in (
            ("new-lease", DispatchResult.FALLTHROUGH),
            ("lease", DispatchResult.CONTINUE),
        ):
            session = fixtures.session()
            session.state.pending_actor_approach = fixtures.pending(session)
            session.state.generation = generation
            session.prepare_request.return_value = preparation
            with (
                self.subTest(generation=generation, preparation=preparation),
                patch(
                    "wakfu_server.application.session_actor_approach.time.monotonic",
                    return_value=11,
                ),
            ):
                session.resume_actor_approach()
                session.dispatch_request.assert_not_called()
                self.assertIsNone(session.state.pending_actor_approach)


class NpcApproachTargetTests(unittest.TestCase):
    def setUp(self):
        self.character = dict(id=7, map_id=527, instance_id=0, x=0, y=0, z=0)
        self.row = dict(
            actor_id=-4000000000000000,
            reference_id=123,
            map_id=527,
            instance_id=0,
            x=9,
            y=0,
            z=0,
            action_ids=[42],
            dialogue_root=10,
            interaction_range=2,
        )
        self.store = Mock()
        self.db = Mock()

    def test_npc_approaches_require_edges_and_allow_the_same_cell(self):
        row = dict(self.row, x=3, interaction_range=1)
        terrain = corridor(5)
        goals = npc_approach_target.approach_cells(terrain, row)
        self.assertEqual(goals, {(2, 0, 0), (3, 0, 0)})
        self.assertEqual(
            approach_path(terrain, (0, 0, 0), goals.__contains__)[-1], (2, 0, 0)
        )
        self.assertEqual(
            approach_path(terrain, (3, 0, 0), goals.__contains__), ((3, 0, 0),)
        )
        wall = graph(
            terrain.cells,
            [(a, b) for a, b in terrain.edges if (a, b) != ((2, 0, 0), (3, 0, 0))],
        )
        goals = npc_approach_target.approach_cells(wall, row)
        self.assertNotIn((2, 0, 0), goals)
        with self.assertRaises(ValueError):
            approach_path(wall, (0, 0, 0), goals.__contains__)

    def test_emerald_intro_npcs_use_their_pinned_public_approaches(self):
        from wakfu_server.combat_terrain import map_geometry

        for actor, reference, map_id, center, stance in (
            (-1776810790485981, 4688, 527, (11, 155, 0), (9, 155, 0)),
            (-1706442046308330, 5459, 1385, (20, 17, 1), (19, 17, 1)),
        ):
            with self.subTest(actor=actor):
                terrain = prepare_geometry(map_geometry(map_id))
                row = dict(
                    self.row,
                    actor_id=actor,
                    reference_id=reference,
                    map_id=map_id,
                    x=center[0],
                    y=center[1],
                    z=center[2],
                    interaction_range=4,
                )
                self.assertIn(center, terrain.cells)
                self.assertFalse(terrain.incoming.get(center))
                goals = npc_approach_target.approach_cells(terrain, row)
                self.assertEqual(
                    approach_path(terrain, stance, goals.__contains__), (stance,)
                )
                foreign = npc_approach_target.approach_cells(
                    terrain, dict(row, instance_id=1)
                )
                self.assertEqual(foreign, {center})
                with self.assertRaises(ApproachUnavailable):
                    approach_path(terrain, stance, foreign.__contains__)

    def test_huly_is_reachable_from_both_adjacent_walkable_cells(self):
        row = dict(
            self.row,
            actor_id=-1706442046308322,
            reference_id=5461,
            map_id=1385,
            x=-17,
            y=-4,
            z=17,
            interaction_range=4,
        )
        terrain, physical = npc_approach_target.exploration_geometry(row["map_id"])
        self.assertTrue(physical)
        self.assertFalse(terrain.incoming.get((-17, -4, 17)))
        goals = npc_approach_target.exploration_approach_cells(terrain, row)
        for stance in ((-17, -3, 17), (-16, -4, 17)):
            with self.subTest(stance=stance):
                self.assertEqual(
                    approach_path(terrain, stance, goals.__contains__), (stance,)
                )

    def test_kheperalia_is_reachable_from_the_main_rii_path(self):
        row = dict(
            self.row,
            actor_id=-1706442046308328,
            reference_id=5467,
            map_id=1385,
            x=12,
            y=32,
            z=1,
            interaction_range=4,
        )
        terrain, physical = npc_approach_target.exploration_geometry(row["map_id"])
        self.assertTrue(physical)
        self.assertFalse(terrain.incoming.get((12, 32, 1)))
        goals = npc_approach_target.exploration_approach_cells(terrain, row)
        self.assertIn((11, 32, 1), goals)
        path = approach_path(terrain, (9, 25, 1), goals.__contains__)
        self.assertIn(path[-1], goals)
        self.assertLessEqual(len(path), 7)

    def test_astrub_grandmother_is_reachable_after_the_arrival_cinematic(self):
        from wakfu_server import astrub_arrival_scene as arrival

        x, y, z = arrival.GRANDMOTHER_POSITION
        row = dict(
            self.row,
            actor_id=-1776810787923716,
            reference_id=arrival.GRANDMOTHER_REFERENCE_ID,
            map_id=arrival.MAP_ID,
            instance_id=arrival.INSTANCE_ID,
            x=x,
            y=y,
            z=z,
            interaction_range=4,
        )
        terrain, physical = npc_approach_target.exploration_geometry(row["map_id"])
        self.assertTrue(physical)
        self.assertFalse(terrain.incoming.get(arrival.GRANDMOTHER_POSITION))
        goals = npc_approach_target.exploration_approach_cells(terrain, row)
        self.assertIn((-1, -2, 0), goals)
        self.assertEqual(
            approach_path(terrain, arrival.FINISH_POSITION, goals.__contains__),
            (arrival.FINISH_POSITION, (-3, -3, 0)),
        )

    def test_malformed_and_choice_packets_do_not_resolve_or_access_store(self):
        for opcode, body in ((13222, b"short"), (12535, bytes(12)), (12058, bytes(8))):
            with self.subTest(opcode=opcode):
                self.assertIsNone(
                    npc_approach_target.resolve(
                        self.store, self.character, opcode, body
                    )
                )
        self.store.connection.assert_not_called()

    def test_generic_click_and_native_open_resolve_same_published_actor(self):
        from contextlib import nullcontext

        self.store.connection.return_value = nullcontext(self.db)
        from wakfu_server import quest_npc

        with (
            patch("wakfu_server.npc_world.load_scene", return_value=[self.row]),
            patch.object(quest_npc, "publication", return_value=None),
        ):
            for opcode, body in (
                (13222, struct.pack(">qq", self.row["actor_id"], 42)),
                (12535, struct.pack(">ibq", 10, 2, self.row["actor_id"])),
            ):
                self.store.connection.return_value = nullcontext(self.db)
                with self.subTest(opcode=opcode):
                    self.assertEqual(
                        npc_approach_target.resolve(
                            self.store, self.character, opcode, body
                        ),
                        self.row,
                    )

    def test_stale_quest_publication_does_not_block_native_rii_npc_clicks(self):
        from contextlib import nullcontext
        from wakfu_server import quest_npc, rii_dialogue_gate

        character = dict(self.character, map_id=1385)
        self.store.connection.side_effect = lambda: nullcontext(self.db)
        self.db.execute.return_value.fetchone.return_value = {"value": {}}
        with (
            patch.object(quest_npc, "source_contract_digest", return_value="current"),
            patch.object(quest_npc.LOGGER, "warning"),
            patch.object(npc_approach_target.npc_world, "load_scene") as load_scene,
        ):
            for actor, reference, action in (
                (-1706442046308322, 5461, 1243),
                (-1706442046308328, 5467, 1255),
            ):
                with self.subTest(actor=actor):
                    row = dict(
                        self.row,
                        actor_id=actor,
                        reference_id=reference,
                        map_id=1385,
                        action_ids=[action],
                    )
                    load_scene.return_value = [row]
                    body = struct.pack(">qq", actor, action)
                    self.assertEqual(
                        npc_approach_target.resolve(self.store, character, 13222, body),
                        row,
                    )
                    self.assertIsNone(
                        quest_npc.try_native_overlay(
                            self.store,
                            1,
                            "current",
                            character,
                            actor,
                            action,
                            character_provider=lambda: character,
                            provider_field=None,
                        )
                    )
                    self.assertTrue(
                        rii_dialogue_gate.allow(13222, body, character, None)
                    )
            self.store.lock_character.assert_not_called()
            with self.assertRaises(quest_npc.StaleConversationPublication):
                quest_npc.publication(self.db)

    def test_quest_target_uses_published_interaction_anchor(self):
        from contextlib import nullcontext
        from wakfu_server import quest_npc

        anchor = dict(x=8, y=0, z=1)
        row = dict(self.row, provenance=quest_npc.PREFIX + "fixture")
        row["_quest_publication"] = (
            dict(placements=[dict(row=self.row, interaction_anchor=anchor)]),
        )
        self.store.connection.return_value = nullcontext(self.db)
        with patch("wakfu_server.npc_world.load_scene", return_value=[row]):
            result = npc_approach_target.resolve(
                self.store,
                self.character,
                13222,
                struct.pack(">qq", row["actor_id"], 42),
            )
        self.assertEqual(tuple(result[key] for key in ("x", "y", "z")), (8, 0, 1))
        self.assertEqual(row["x"], 9)

    def test_sewer_mercenary_accepts_adjacent_platform_and_ground_anchor(self):
        from contextlib import nullcontext
        from wakfu_server import quest_npc

        actor = -2251799934978333
        publication = quest_npc._reviewed_source()
        item = next(
            p for p in publication["placements"] if p["row"]["actor_id"] == actor
        )
        row = dict(item["row"], _quest_publication=(publication,))
        geometry, exact = npc_approach_target.exploration_geometry(546)
        self.assertTrue(exact)
        self.assertFalse(geometry.incoming.get((-26, 15, 8)))
        body = struct.pack(">qq", actor, 598)
        self.store.connection.side_effect = lambda: nullcontext(self.db)
        with patch("wakfu_server.npc_world.load_scene", return_value=[row]):
            for start in ((-26, 16, 8), (-28, 19, 0)):
                character = dict(self.character, map_id=546, **dict(zip("xyz", start)))
                target = npc_approach_target.resolve(self.store, character, 13222, body)
                goals = npc_approach_target.exploration_approach_cells(geometry, target)
                self.assertEqual(
                    approach_path(geometry, start, goals.__contains__), (start,)
                )
                self.assertTrue(quest_npc._nearby_placement(character, row, item))
                if start[2] == 8:
                    self.assertEqual(goals, {start})
        for change in (
            dict(y=17),
            dict(x=-25),
            dict(x=-27, y=15),
            dict(z=7),
            dict(map_id=527),
            dict(instance_id=1),
        ):
            character = dict(
                dict(self.character, map_id=546, x=-26, y=16, z=8), **change
            )
            self.assertFalse(quest_npc._nearby_placement(character, row, item), change)

    def test_jenry_spawns_and_accepts_dialogue_on_land_clear_of_the_astrub_boat(self):
        from contextlib import nullcontext
        from wakfu_server import generic_transports, npc_world, quest_npc
        from wakfu_server.achievements.conversation import placement_signature
        from wakfu_server.objectives.environmental_random_rosters import _scene_cells

        actor = -2251799934992048
        contract = quest_npc._reviewed_source()
        item = next(p for p in contract["placements"] if p["row"]["actor_id"] == actor)
        row = dict(item["row"], _quest_publication=(contract,))
        evidence = placement_signature(row)
        opcode, packet = npc_world.spawn(row)
        self.assertEqual(opcode, 12608)
        self.assertEqual(struct.unpack_from(">q", packet, 3)[0], actor)
        length = struct.unpack_from(">H", packet, 31)[0]
        self.assertEqual(
            struct.unpack_from(">hiihqB", packet, 33 + length),
            (2805, -145, 119, 0, 527, 3),
        )
        character = dict(self.character, x=-145, y=120)
        self.store.connection.return_value = nullcontext(self.db)
        with (
            patch.object(npc_world, "load_scene", return_value=[row]),
            patch("wakfu_server.npc_placements.load_scene", return_value=[]),
        ):
            target = npc_approach_target.resolve(
                self.store, character, 13222, struct.pack(">qq", actor, 436)
            )
            self.assertIn((-145, 119), _scene_cells(self.db, 527, 0))
        floor = (-145, 119, 0)
        start = (-145, 120, 0)
        geometry, exact = npc_approach_target.exploration_geometry(527)
        self.assertTrue(exact)
        self.assertIn(start, geometry.incoming[floor])
        goals = npc_approach_target.exploration_approach_cells(geometry, target)
        self.assertEqual(approach_path(geometry, start, goals.__contains__), (start,))
        self.assertTrue(quest_npc._nearby_placement(character, row, item))
        self.assertFalse(quest_npc._nearby_placement(dict(character, z=-4), row, item))
        boat = generic_transports.source(527, 26910)
        self.assertEqual(boat["approach_positions"], [dict(x=-145, y=122, z=-3)])
        self.assertEqual(boat["destinations"][0]["map_id"], 1089)
        self.assertEqual(placement_signature(row), evidence)
        self.assertTrue(quest_npc.qualified_placement(row, published=(contract,)))
        changed = dict(row, direction=7)
        self.assertIs(npc_world.physical_placement(changed), changed)

    def test_sufokia_laura_faces_open_sand_and_keeps_her_scientist_dialogue(self):
        from contextlib import nullcontext
        from wakfu_server import npc_world, quest_npc
        from wakfu_server.achievements.conversation import placement_signature

        actor = -2251799934992704
        contract = quest_npc._reviewed_source()
        item = next(p for p in contract["placements"] if p["row"]["actor_id"] == actor)
        row = dict(item["row"], _quest_publication=(contract,))
        evidence = placement_signature(row)
        opcode, payload = npc_world.spawn(row)
        self.assertEqual(opcode, 12608)
        length = struct.unpack_from(">H", payload, 31)[0]
        self.assertEqual(
            struct.unpack_from(">hiihqB", payload, 33 + length),
            (3827, -7, -1, -15, 1003, 3),
        )
        character = dict(self.character, map_id=1003, x=-8, y=-1, z=-15)
        self.store.connection.return_value = nullcontext(self.db)
        with patch.object(npc_world, "load_scene", return_value=[row]):
            target = npc_approach_target.resolve(
                self.store, character, 13222, struct.pack(">qq", actor, 704)
            )
        self.assertEqual(tuple(target[k] for k in "xyz"), (-7, -1, -15))
        geometry, exact = npc_approach_target.exploration_geometry(1003)
        self.assertTrue(exact)
        self.assertEqual(len(geometry.incoming[(-7, -1, -15)]), 4)
        goals = npc_approach_target.exploration_approach_cells(geometry, target)
        self.assertIn((-8, -1, -15), goals)
        self.assertTrue(quest_npc._nearby_placement(character, row, item))
        self.assertEqual(placement_signature(row), evidence)
        self.assertEqual(item["running_roots"]["2704"], 3227)
        self.assertIn([3273, 8072, 0], item["graph"])
        changed = dict(row, instance_id=1)
        self.assertIs(npc_world.physical_placement(changed), changed)

    def test_school_thomas_clears_the_arch_and_keeps_the_sword_trial_approach(self):
        from contextlib import nullcontext
        from wakfu_server import npc_world, quest_npc

        actor = -2251799934952785
        contract = quest_npc._reviewed_source()
        item = next(p for p in contract["placements"] if p["row"]["actor_id"] == actor)
        row = dict(item["row"], _quest_publication=(contract,))
        opcode, payload = npc_world.spawn(row)
        self.assertEqual(opcode, 12608)
        length = struct.unpack_from(">H", payload, 31)[0]
        self.assertEqual(
            struct.unpack_from(">hiihqB", payload, 33 + length),
            (3917, 57, -1, 0, 1019, 3),
        )
        character = dict(self.character, map_id=1019, **item["interaction_anchor"])
        self.store.connection.return_value = nullcontext(self.db)
        with patch.object(npc_world, "load_scene", return_value=[row]):
            target = npc_approach_target.resolve(
                self.store, character, 13222, struct.pack(">qq", actor, 725)
            )
        self.assertEqual(tuple(target[k] for k in "xyz"), (57, -1, 0))
        geometry, exact = npc_approach_target.exploration_geometry(1019)
        self.assertTrue(exact)
        self.assertIn((58, -1, 0), geometry.incoming[(57, -1, 0)])
        goals = npc_approach_target.exploration_approach_cells(geometry, target)
        self.assertIn((58, -1, 0), goals)
        self.assertTrue(quest_npc._nearby_placement(character, row, item))
        self.assertTrue(quest_npc._nearby_placement(dict(character, x=53), row, item))
        self.assertFalse(quest_npc._nearby_placement(dict(character, x=52), row, item))
        self.assertEqual(row["x"], 59)
        self.assertIn([3324, 8229, 3326], item["graph"])
        for changed in (
            dict(row, x=58),
            dict(row, actor_id=actor - 1),
            dict(row, instance_id=1),
        ):
            self.assertIs(npc_world.physical_placement(changed), changed)

    def test_rushu_both_palace_audiences_use_the_open_floor_outside_the_arch(self):
        from contextlib import nullcontext
        from wakfu_server import npc_world, quest_npc
        from wakfu_server.combat_geometry import reachable

        actor = -2251799934995763
        contract = quest_npc._reviewed_source()
        item = next(p for p in contract["placements"] if p["row"]["actor_id"] == actor)
        row = dict(item["row"], _quest_publication=(contract,))
        opcode, payload = npc_world.spawn(row)
        self.assertEqual(opcode, 12608)
        length = struct.unpack_from(">H", payload, 31)[0]
        self.assertEqual(
            struct.unpack_from(">hiihqB", payload, 33 + length),
            (5763, -50, 8, -4, 1391, 5),
        )
        stance = (-49, 8, -4)
        character = dict(self.character, map_id=1391, **dict(zip("xyz", stance)))
        self.store.connection.return_value = nullcontext(self.db)
        with patch.object(npc_world, "load_scene", return_value=[row]):
            target = npc_approach_target.resolve(
                self.store, character, 13222, struct.pack(">qq", actor, 1386)
            )
        floor = (-50, 8, -4)
        self.assertEqual(tuple(target[k] for k in "xyz"), floor)
        geometry, exact = npc_approach_target.exploration_geometry(1391)
        self.assertTrue(exact)
        self.assertIn(stance, geometry.incoming[floor])
        self.assertIn(
            stance, npc_approach_target.exploration_approach_cells(geometry, target)
        )
        for arrival in ((-46, 6, -4), (-47, 6, -4)):
            self.assertIn(
                stance, reachable(arrival, geometry.cells - {floor}, geometry.outgoing)
            )
        self.assertTrue(quest_npc._nearby_placement(character, row, item))
        for change in (dict(x=-48), dict(z=58), dict(instance_id=1)):
            self.assertFalse(
                quest_npc._nearby_placement(dict(character, **change), row, item)
            )
        self.assertTrue(quest_npc.qualified_placement(row, published=(contract,)))
        self.assertEqual(
            [b["root"] for b in item["running_root_branches"]["4996"]], [5609, 6268]
        )
        for changed in (dict(row, instance_id=1), dict(row, z=-4)):
            self.assertIs(npc_world.physical_placement(changed), changed)

    def test_smooth_wall_ullu_keeps_the_personal_approach_and_visible_idle(self):
        from wakfu_server import npc_world, quest_npc

        contract = quest_npc._reviewed_source()
        for quest, pose, signed in (
            (3236, (-86, -6, 0), 3),
            (3241, (-152, -31, 0), 4),
        ):
            actor = -2251799934990000 - quest
            item = next(
                p for p in contract["placements"] if p["row"]["actor_id"] == actor
            )
            row = dict(item["row"], _quest_publication=(contract,))
            opcode, payload = npc_world.spawn(row)
            self.assertEqual(opcode, 12608)
            length = struct.unpack_from(">H", payload, 31)[0]
            self.assertEqual(
                struct.unpack_from(">hiihqB", payload, 33 + length),
                (4274, *pose, 1120, 3),
            )
            self.assertEqual(row["direction"], signed)
            self.assertEqual(row["action_ids"], [864])
            character = dict(self.character, map_id=1120, **item["interaction_anchor"])
            self.assertTrue(quest_npc._nearby_placement(character, row, item))
            self.assertFalse(
                quest_npc._nearby_placement(dict(character, x=0), row, item)
            )

    def test_village_karlin_clears_the_gate_and_preserves_paired_travel(self):
        from contextlib import nullcontext
        from wakfu_server import npc_world, quest_npc
        from wakfu_server.npc_paired_travel import validate_paired_arrival

        contract = quest_npc._reviewed_source()
        placements = contract["placements"]
        actor = -2251799934854552
        inside = next(p for p in placements if p["row"]["actor_id"] == actor)
        outside = next(p for p in placements if p["row"]["actor_id"] == actor + 1)
        row = dict(inside["row"], _quest_publication=(contract,))
        opcode, payload = npc_world.spawn(row)
        self.assertEqual(opcode, 12608)
        length = struct.unpack_from(">H", payload, 31)[0]
        self.assertEqual(
            struct.unpack_from(">hiihqB", payload, 33 + length),
            (4551, -4, -4, 0, 1157, 3),
        )
        character = dict(self.character, map_id=1157, **inside["interaction_anchor"])
        self.store.connection.return_value = nullcontext(self.db)
        with patch.object(npc_world, "load_scene", return_value=[row]):
            target = npc_approach_target.resolve(
                self.store, character, 13222, struct.pack(">qq", actor, 926)
            )
        self.assertEqual(tuple(target[k] for k in "xyz"), (-4, -4, 0))
        geometry, exact = npc_approach_target.exploration_geometry(1157)
        self.assertTrue(exact)
        goals = npc_approach_target.exploration_approach_cells(geometry, target)
        self.assertIn((-4, 0, 0), goals)
        self.assertTrue(quest_npc._nearby_placement(character, row, inside))
        self.assertFalse(quest_npc._nearby_placement(dict(character, y=1), row, inside))
        for anchor in ((-1, 2, 0), (-32, -29, 40)):
            path = approach_path(
                geometry, (-4, 0, 0), anchor.__eq__, blocked=[(-4, -4, 0)]
            )
            self.assertEqual(path[-1], anchor)
        for source, replies, destination in (
            (outside, {10154, 10141}, dict(map_id=1157, instance_id=0, x=-4, y=0, z=0)),
            (inside, {10240}, dict(map_id=792, instance_id=0, x=-116, y=-123, z=-80)),
        ):
            arrivals = source["choice_paired_arrivals"]
            self.assertEqual({a["choice_id"] for a in arrivals}, replies)
            for declaration in arrivals:
                self.assertEqual(
                    validate_paired_arrival(placements, source, declaration),
                    destination,
                )
        for unchanged in (outside["row"], dict(row, instance_id=1), dict(row, x=-3)):
            self.assertIs(npc_world.physical_placement(unchanged), unchanged)

    def test_native_magnum_story_overlay_uses_attested_anchor_and_real_floor(self):
        import json
        from contextlib import nullcontext
        from pathlib import Path

        from wakfu_server import quest_npc
        from wakfu_server.combat_geometry import published_geometry

        contract_path = (
            Path(__file__).parents[1]
            / "wakfu_server/maps/native_quest_conversation_contracts.json"
        )
        contract = json.loads(contract_path.read_text())
        placement = next(
            item
            for item in contract["placements"]
            if item["row"]["actor_id"] == -1724034232352753
        )
        physical = placement["row"]
        native = dict(
            actor_id=physical["actor_id"],
            reference_id=physical["reference_id"],
            map_id=physical["map_id"],
            instance_id=physical["instance_id"],
            x=physical["x"],
            y=physical["y"],
            z=physical["z"],
            direction=physical["direction"],
            action_ids=[703],
            dialogue_root=physical["dialogue_root"],
            interaction_range=physical["interaction_range"],
            provenance="native-provider",
        )
        native_source = dict(
            actor_id=physical["actor_id"],
            reference_id=physical["reference_id"],
            map_id=physical["map_id"],
            instance_id=physical["instance_id"],
            x=physical["x"],
            y=physical["y"],
            z=physical["z"],
            direction=physical["direction"],
            level=100,
            visual_id=117903819,
            name_es="Magnum Deskhalzo",
            native_action_ids=[703],
            enabled=True,
            source_sha256=placement["existing_native_actor"]["source_sha256"],
        )
        self.character = dict(id=7, map_id=1134, instance_id=0, x=15, y=7, z=0)
        self.store.connection.return_value = nullcontext(self.db)
        self.db.execute.return_value.fetchone.return_value = native_source
        with (
            patch("wakfu_server.npc_world.load_scene", return_value=[native]),
            patch.object(quest_npc, "publication", return_value=(contract,)),
        ):
            result = npc_approach_target.resolve(
                self.store,
                self.character,
                13222,
                struct.pack(">qq", physical["actor_id"], 703),
            )

        # The clicked actor stays on its native waypoint; only this response is
        # projected onto the source-attested, reachable approach floor.
        self.assertEqual(tuple(native[key] for key in ("x", "y", "z")), (16, 8, 0))
        self.assertEqual(tuple(result[key] for key in ("x", "y", "z")), (16, 7, 0))
        geometry = published_geometry(1134)
        goals = npc_approach_target.approach_cells(geometry, result)
        self.assertIn((16, 7, 0), goals)
        self.assertIn((15, 7, 0), goals)
        self.assertEqual(
            approach_path(geometry, (15, 7, 0), goals.__contains__),
            ((15, 7, 0),),
        )

        # Reattestation of the existing physical source rejects drift before
        # the published overlay can redirect a click.
        changed_source = dict(native_source, x=17)
        self.db.execute.return_value.fetchone.return_value = changed_source
        with (
            patch("wakfu_server.npc_world.load_scene", return_value=[native]),
            patch.object(quest_npc, "publication", return_value=(contract,)),
            self.assertRaisesRegex(ValueError, "source changed"),
        ):
            npc_approach_target.resolve(
                self.store,
                self.character,
                13222,
                struct.pack(">qq", physical["actor_id"], 703),
            )

        # With no active overlay, the native provider remains authoritative.
        self.db.execute.return_value.fetchone.return_value = native_source
        from wakfu_server import weekly_hunter_npc

        with (
            patch.object(weekly_hunter_npc, "_actor", return_value=native_source),
            patch.object(quest_npc, "publication", return_value=None),
        ):
            fallback = npc_approach_target.resolve(
                self.store,
                self.character,
                13222,
                struct.pack(">qq", physical["actor_id"], 703),
            )
        self.assertEqual(fallback["actor_id"], physical["actor_id"])
        self.assertEqual(tuple(fallback[key] for key in ("x", "y", "z")), (16, 8, 0))

    def test_special_ruel_requires_enablement_and_current_scene(self):
        from contextlib import nullcontext
        from wakfu_server import ruel_hunt_npc

        row = ruel_hunt_npc.placement()
        body = struct.pack(">qq", ruel_hunt_npc.ACTOR, ruel_hunt_npc.ACTION)
        for enabled, scene, expected in (
            (True, row["map_id"], row),
            (False, row["map_id"], None),
            (True, row["map_id"] + 1, None),
        ):
            self.store.connection.return_value = nullcontext(self.db)
            with (
                self.subTest(enabled=enabled, scene=scene),
                patch("wakfu_server.ruel_hunt_npc._enabled", return_value=enabled),
            ):
                self.assertEqual(
                    npc_approach_target.resolve(
                        self.store, dict(self.character, map_id=scene), 13222, body
                    ),
                    expected,
                )


if __name__ == "__main__":
    unittest.main()
