"""Owned story native links preserve literal portal and progression guards."""

import json
from pathlib import Path
import struct
import unittest
from unittest.mock import Mock, patch

from wakfu_server import generic_transports, owned_story_native_links as links
from wakfu_server import owned_story_mechanics as mechanics
from wakfu_server.dungeon_encounters import room_members
from wakfu_server import owned_story_controller as controller
from wakfu_server.combat_geometry import published_geometry
from wakfu_server.monsters import reference
from wakfu_server.owned_story_configuration import compile_story

ROOT = Path(__file__).parents[1] / "wakfu_server/maps/owned_story_profiles"


class OwnedStoryNativeLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.selected = json.loads((ROOT / "zinit-reef-980.json").read_text())
        cls.native = json.loads((ROOT / "zinit-reef-980.native.v1.json").read_text())

    @staticmethod
    def body(source, destination, flag=0, mode=2):
        return struct.pack(">qiBi", source, destination, flag, mode)

    @staticmethod
    def character(source, *, item=False):
        position = source["approach_positions"][0]
        return dict(
            id=7,
            account_id=3,
            map_id=980,
            instance_id=99,
            x=position["x"],
            y=position["y"],
            z=position["z"],
            level=1,
            effective_level=1,
            inventory_items=(
                [dict(uid=7001, reference=18722, quantity=1)] if item else []
            ),
            quest_items=[],
            account_quest_items=[],
        )

    def test_cemetery_stadium_exit_requires_mimi_followup_and_uses_durable_exit(self):
        from wakfu_server import dungeon_exit
        from wakfu_server.achievements import mission_toolkit

        selected = json.loads((ROOT / "old-bonta-cemetery-1034.json").read_text())
        source = generic_transports.source(1034, 26233)
        character = dict(self.character(source), map_id=1034)
        db, store = Mock(), Mock()
        db.execute.return_value.rowcount = 1
        saved = dict(character, instance_id=0, map_id=1035, x=0, y=1, z=0)
        store.character.return_value = saved
        progress = dict(
            running=[2767], active=[2767], completed=[2766], objectives=[5573]
        )

        def travel():
            return links.travel(
                db,
                store,
                3,
                "lease",
                character,
                self.body(26233, 2374),
                source_allowed=lambda current, src: (
                    src == source and tuple(current[k] for k in "xyz") == (27, -46, -4)
                ),
                in_fight=lambda _: False,
            )

        with (
            patch.object(
                controller, "_scope", return_value=(selected, {"stadium-discovered"})
            ),
            patch.object(controller.storage, "load_locked", return_value=progress),
            patch.object(dungeon_exit, "_leave") as leave,
            patch.object(
                mission_toolkit, "settle", return_value=[(13832, b"stadium")]
            ) as settle,
        ):
            with self.assertRaisesRegex(ValueError, "item or world condition"):
                travel()
            leave.assert_not_called()
            settle.assert_not_called()
            progress.update(
                running=[2768],
                active=[2768],
                completed=[2766, 2767],
                objectives=[5573, 5574],
            )
            result = travel()
            self.assertFalse(result["internal"])
            self.assertEqual(result["outcome"]["packets"], [])
            leave.assert_called_once()
            self.assertIs(leave.call_args.kwargs["_db"], db)
            self.assertEqual(
                leave.call_args.kwargs["destination_for"](),
                dict(map_id=1035, x=0, y=1, z=0),
            )
            settle.assert_called_once_with(
                db,
                store,
                saved,
                token="owned-native-exit:99:2374",
                kind="transport_entered",
                reference=2374,
            )
            query, values = db.execute.call_args.args
            self.assertIn("o.transition_kind='exit' AND o.status='pending'", query)
            self.assertIn("o.mission_packets ||", query)
            self.assertEqual(values[0].obj, [[13832, b"stadium".hex()]])
            self.assertEqual(values[1:], (99, 7, "lease", 1034, 1035, 0, 1, 0))
            with (
                patch.dict(saved, x=1),
                self.assertRaisesRegex(ValueError, "public stadium"),
            ):
                travel()
            settle.assert_called_once()
            db.execute.return_value.rowcount = 0
            with self.assertRaisesRegex(ValueError, "pending stadium transition"):
                travel()

    def test_flex_lab_first_victory_releases_the_corridor_and_restores_it_on_return(
        self,
    ):
        from wakfu_server import owned_story_auto_start
        from wakfu_server.application import owned_story_dispatch

        config = json.loads(
            (ROOT / "ereboria-5057-flex-lab-1383.configuration.json").read_text()
        )
        selected = config["topology"]["owned_story_controller"]
        owner = dict(id=7, account_id=3, instance_id=99, map_id=1383, x=0, y=0, z=0)
        gates = set(range(33792, 33797))
        cells = {(x, -8, 0) for x in range(-2, 3)}
        before = {"lab-owner-ready"}
        self.assertTrue(
            cells <= controller.collision_projection(selected, before)["blocked"]
        )
        self.assertTrue(gates <= owned_story_dispatch._visible_ids(selected, owner))
        store = Mock()
        store.now.return_value.timestamp.return_value = 1000
        with (
            patch.object(controller.storage, "record_event", return_value=True),
            patch.object(
                controller.storage,
                "load_locked",
                return_value=dict(
                    running=[5057],
                    active=[5057],
                    objectives=[10514],
                    completed=[],
                ),
            ),
        ):
            outcome = controller._settle(
                Mock(),
                store,
                owner,
                selected,
                before,
                kind="room_victory",
                reference=1,
                evidence=dict(fight_id=3761, room_order=1),
                apply_effects=lambda *_: [],
            )
        self.assertEqual(outcome["step"], "lab-flex-stage-1-settled")
        after = before | {outcome["step"]}
        restored = controller.element_packets(selected, after)
        self.assertEqual(tuple(outcome["packets"]), tuple(restored))
        self.assertEqual(
            {
                struct.unpack_from(">q", body)[0]
                for opcode, body in restored
                if opcode == 12344
            },
            gates,
        )
        for _, body in restored:
            self.assertEqual(
                struct.unpack_from(">h6Bi", body, 17), (0, 1, 0, 0, 0, 0, 0, 0)
            )
        movement = controller.collision_projection(selected, after)
        self.assertTrue(cells <= movement["opened"])
        self.assertFalse(cells & movement["blocked"])
        self.assertNotIn(2, owned_story_auto_start.ready_room_orders(config, owner))
        self.assertIn(
            2, owned_story_auto_start.ready_room_orders(config, dict(owner, x=8, y=-33))
        )

    def test_enurado_extraction_releases_both_strips_only_on_floor_arrival(self):
        from wakfu_server.application import owned_story_dispatch

        owner = dict(id=7, account_id=3, instance_id=99, map_id=855)
        generic, doors = {23198, 23199, 23200}, {23027, 23028, 23029}
        cells = {(x, y, 31) for x in (-6, -5, -4) for y in (-180, -195)}
        store = Mock()
        store.now.return_value.timestamp.return_value = 1000

        def flags(packets):
            result = {}
            for opcode, body in packets:
                if opcode != 12344:
                    continue
                uid, length = struct.unpack_from(">qH", body)
                self.assertEqual(length, len(body) - 10)
                self.assertNotIn(uid, result)
                result[uid] = struct.unpack_from(">h6Bi", body, 17)
            return result

        for suffix in ("", ".xelorium.v2"):
            with self.subTest(suffix=suffix):
                config = json.loads(
                    (
                        ROOT / f"enurado-voyager-chest-855{suffix}.configuration.json"
                    ).read_text()
                )
                selected = config["topology"]["owned_story_controller"]
                for chunk, expected in (
                    ((-1, -10), generic),
                    ((-1, -11), doors),
                    ((-5, -10), {22553}),
                ):
                    visible = owned_story_dispatch._visible_ids(
                        selected, owner, {chunk}
                    )
                    self.assertEqual(visible & (generic | doors | {22553}), expected)

                before = {
                    step["id"]
                    for step in selected["steps"]
                    if step["id"]
                    not in ("extraction-floor-reached", "xelorium-past-departure")
                }
                locked = flags(controller.element_packets(selected, before))
                for uid in generic | doors:
                    self.assertEqual(locked[uid], (1, 1, 0, 0, 1, 1, 0, 0))
                movement = controller.collision_projection(selected, before)
                self.assertTrue(cells <= movement["blocked"])
                self.assertFalse(cells & movement["opened"])
                with patch.object(
                    controller.storage, "record_event", return_value=True
                ):
                    result = controller._settle(
                        Mock(),
                        store,
                        owner,
                        selected,
                        before,
                        kind="native_travel",
                        reference=1867,
                        evidence={"source_id": 23341},
                        apply_effects=lambda *_: [],
                    )
                self.assertEqual(result["step"], "extraction-floor-reached")
                opened = flags(result["packets"])
                self.assertEqual(set(opened), generic | doors)
                after = before | {result["step"]}
                restored = flags(controller.element_packets(selected, after))
                self.assertEqual(locked[22553], restored[22553])
                for uid in generic | doors:
                    self.assertEqual(
                        opened[uid],
                        (int(uid in generic), int(uid in doors), 0, 0, 0, 0, 0, 0),
                    )
                    self.assertEqual(restored[uid], opened[uid])
                movement = controller.collision_projection(selected, after)
                self.assertTrue(cells <= movement["opened"])
                self.assertFalse(cells & movement["blocked"])

    def test_wabbit_temple_gates_follow_entry_and_bow_receipts_across_chunks(self):
        from wakfu_server.application import owned_story_dispatch

        config = json.loads(
            (ROOT / "wabbit-royal-temple-622.configuration.json").read_text()
        )
        selected = config["topology"]["owned_story_controller"]
        owner = dict(id=7, account_id=8, instance_id=99, map_id=622)
        gates = {19725: (8, -19, 0), 19724: (-1, -46, 0), 19726: (-10, -19, 0)}
        for chunk, expected in (
            ((0, -2), {19725}),
            ((-1, -3), {19724, 20060}),
            ((-1, -2), {19726}),
            ((0, 0), set()),
        ):
            with self.subTest(chunk=chunk):
                self.assertEqual(
                    owned_story_dispatch._visible_ids(selected, owner, {chunk}),
                    expected,
                )

        for completed, opened in (
            (set(), set()),
            ({"temple-entered"}, {19725, 19724}),
            ({"temple-entered", "temple-bow-collected"}, set(gates)),
        ):
            with self.subTest(completed=completed):
                movement = controller.collision_projection(selected, completed)
                flags = {}
                for opcode, body in controller.element_packets(selected, completed):
                    object_id, size = struct.unpack_from(">qH", body)
                    if object_id in gates:
                        self.assertEqual((opcode, size), (12344, len(body) - 10))
                        self.assertNotIn(object_id, flags)
                        flags[object_id] = struct.unpack_from(">h6Bi", body, 17)
                self.assertEqual(set(flags), set(gates))
                for object_id, cell in gates.items():
                    closed = int(object_id not in opened)
                    self.assertEqual(
                        flags[object_id], (1, closed, 0, 0, closed, closed, 0, 0)
                    )
                    self.assertEqual(cell in movement["opened"], object_id in opened)
                    self.assertEqual(
                        cell in movement["blocked"], object_id not in opened
                    )

    def test_whisper_prison_grille_opens_once_and_keeps_the_general_key_gate(self):
        from wakfu_server.application import owned_story_dispatch
        from wakfu_server.actor_approach import approach_path
        from wakfu_server.combat_geometry import prepare_geometry

        def grille(packets):
            return [
                struct.unpack_from(">h6Bi", body, 17)[:6]
                for opcode, body in packets
                if opcode == 12344 and struct.unpack_from(">q", body)[0] == 16460
            ]

        config = json.loads(
            (ROOT / "whisper-prison-1299.configuration.json").read_text()
        )
        selected = config["topology"]["owned_story_controller"]
        geometry = prepare_geometry(config["topology"]["exploration_geometry"])
        owner = dict(id=7, account_id=8, instance_id=99, map_id=1299, x=-2, y=0, z=0)
        db, store = Mock(), Mock()
        store.now.return_value.timestamp.return_value = 1000
        completed = set()
        body = bytes.fromhex("000000000000404c00000000")

        def use(actor, packet=body):
            return controller.interact(
                db, store, actor, packet, apply_effects=mechanics.executor(selected)
            )

        self.assertIn(
            16460, owned_story_dispatch._visible_ids(selected, owner, {(-1, 0)})
        )
        progress = dict(running=[4873], active=[4873], completed=[], objectives=[10052])
        with patch.object(controller.storage, "load_locked", return_value=progress):
            self.assertEqual(
                mechanics.object_visuals(db, store, owner, selected, 16460, 0), []
            )
        with (
            patch.object(controller, "_scope", return_value=(selected, completed)),
            patch.object(
                controller.storage, "record_event", return_value=True
            ) as record,
        ):
            with self.assertRaisesRegex(ValueError, "required story phase"):
                use(owner)
            completed.add("prison-arrival")
            with self.assertRaisesRegex(ValueError, "Stand beside"):
                use(dict(owner, x=-1))
            with self.assertRaisesRegex(ValueError, "Unsupported"):
                use(owner, struct.pack(">qHH", 16460, 17, 0))
            self.assertEqual(
                grille(controller.element_packets(selected, completed)),
                [(1, 1, 1, 0, 1, 1)],
            )
            self.assertIn(
                (-3, 0, 0),
                controller.collision_projection(selected, completed)["blocked"],
            )
            result = use(owner)
            self.assertEqual(result["step"], "prison-entrance-open")
            self.assertEqual(grille(result["packets"]), [(0, 0, 0, 0, 0, 0)])
            self.assertEqual(
                record.call_args.args[-1]["profile_sha256"],
                controller._digest(selected),
            )
            completed.add(result["step"])
            self.assertFalse(use(dict(owner, x=-4))["applied"])
            record.assert_called_once()
        self.assertEqual(
            grille(controller.element_packets(selected, completed)),
            grille(result["packets"]),
        )
        movement = controller.collision_projection(selected, completed)
        self.assertIn((-3, 0, 0), movement["opened"])
        self.assertIn((-16, 0, 0), movement["blocked"])
        for start, end in ((-2, -10), (-10, 1)):
            path = approach_path(
                geometry,
                (start, 0, 0),
                lambda cell: cell == (end, 0, 0),
                blocked=movement["blocked"],
            )
            self.assertIn((-3, 0, 0), path)
        gate = dict(kind="interactive", reference=16328, wire_action=17)
        self.assertIsNone(controller.plan(selected, completed, **gate))
        step = controller.plan(selected, completed | {"prison-general-victory"}, **gate)
        self.assertIn(
            dict(kind="native_item_gate", reference=14553, quantity=1, consume=False),
            step["effects"],
        )

    def test_sanctuary_arrival_releases_only_the_stacked_west_portal(self):
        from contextlib import nullcontext
        from wakfu_server import world_static
        from wakfu_server.application import (
            owned_object_trial_dispatch,
            owned_story_dispatch,
        )
        from wakfu_server.actor_approach import approach_path
        from wakfu_server.combat_geometry import prepare_geometry

        config = json.loads(
            (ROOT / "ohwymi-sanctuary-807.configuration.v2.json").read_text()
        )
        selected = config["topology"]["owned_story_controller"]
        entrance, portal = (0, 52, -12), (-5, 34, -12)
        owner = dict(id=7, account_id=3, instance_id=99, map_id=807, x=0, y=52, z=-12)
        standing = dict(owner, x=-5, y=34)
        body = self.body(21844, 1598)
        completed = set()
        db, store = Mock(), Mock()
        store.connection.return_value = nullcontext(db)
        store.character.return_value = owner
        store.now.return_value.timestamp.return_value = 1000

        def flags(packets):
            return sorted(
                (
                    struct.unpack_from(">q", data)[0],
                    struct.unpack_from(">h6Bi", data, 17)[:6],
                )
                for opcode, data in packets
                if opcode == 12344
                and struct.unpack_from(">q", data)[0] in (21811, 21812, 21813, 21844)
            )

        def travel(packet):
            return links.travel(
                db,
                store,
                3,
                "lease",
                standing,
                packet,
                source_allowed=lambda actor, source: tuple(actor[k] for k in "xyz")
                == tuple(source[k] for k in "xyz"),
                in_fight=lambda _: False,
            )

        self.assertEqual(
            struct.unpack_from(">h6B", world_static.dynamic_state(807, 21813), 7)[:6],
            (1, 1, 1, 0, 1, 1),
        )
        self.assertEqual(
            flags(controller.element_packets(selected, completed)),
            [(21813, (1, 1, 0, 0, 1, 1)), (21844, (1, 0, 0, 0, 0, 0))],
        )
        self.assertIn(
            portal, controller.collision_projection(selected, completed)["blocked"]
        )
        with (
            patch.object(controller, "_scope", return_value=(selected, completed)),
            patch.object(controller.storage, "record_event", return_value=True),
            patch.object(mechanics, "move", return_value=(123, b"move")) as move,
        ):
            with self.assertRaisesRegex(ValueError, "Malformed"):
                travel(body[:-1])
            with self.assertRaisesRegex(ValueError, "blocking encounter"):
                travel(body)
            move.assert_not_called()
            ready = controller._settle(
                db,
                store,
                owner,
                selected,
                completed,
                kind="world_ready",
                reference=807,
                evidence={},
                apply_effects=lambda *_: [],
            )
            self.assertEqual(ready["step"], "sanctuary-loaded")
            completed.add(ready["step"])
            expected = [(21813, (1, 0, 0, 0, 0, 0)), (21844, (1, 1, 1, 0, 0, 0))]
            self.assertEqual(flags(ready["packets"]), expected)
            self.assertEqual(
                flags(controller.element_packets(selected, completed)), expected
            )
            movement = controller.collision_projection(selected, completed)
            self.assertIn(portal, movement["opened"])
            self.assertFalse({(-5, 39, -12), (-5, 44, -12)} & movement["opened"])
            path = approach_path(
                prepare_geometry(config["topology"]["exploration_geometry"]),
                entrance,
                lambda cell: cell == portal,
                blocked=movement["blocked"],
            )
            self.assertEqual(path[-1], portal)
            self.assertTrue(travel(body)["internal"])
            move.assert_called_once_with(db, standing, [-41, -31, 0], direction=5)
            session = Mock()
            session.state.character = owner
            session.runtime.STORE = store
            with (
                patch.object(owned_object_trial_dispatch, "hydrate"),
                patch.object(owned_story_dispatch, "stage_ready", return_value=False),
                patch.object(
                    owned_story_dispatch, "_configuration", return_value=config
                ),
            ):
                self.assertTrue(owned_story_dispatch.hydrate(session, chunks={(-1, 1)}))
                self.assertEqual(
                    flags(session.runtime.send_batch.call_args.args[-1]), expected
                )

    def test_sanctuary_bridge_opens_only_after_this_visits_boots_chest(self):
        from wakfu_server.application import owned_story_dispatch
        from wakfu_server.actor_approach import ApproachUnavailable, approach_path
        from wakfu_server.combat_geometry import prepare_geometry

        config = json.loads(
            (ROOT / "ohwymi-sanctuary-807.configuration.v2.json").read_text()
        )
        selected = config["topology"]["owned_story_controller"]
        geometry = prepare_geometry(config["topology"]["exploration_geometry"])
        barriers = {
            21814: (0, 30, -12),
            21993: (0, 15, 0),
            21994: (0, 13, 0),
            21995: (0, 11, 0),
        }
        returning, attack, exit_cell = (-4, 34, -12), (5, 5, 0), (7, -11, 0)
        owner = dict(
            id=7,
            account_id=3,
            instance_id=99,
            map_id=807,
            x=-51,
            y=-42,
            z=0,
            account_quest_items=[dict(reference=18103, quantity=1)],
        )
        completed = {"sanctuary-loaded"}
        db, store = Mock(), Mock()
        store.now.return_value.timestamp.return_value = 1000

        def flags(packets):
            return sorted(
                (
                    struct.unpack_from(">q", data)[0],
                    struct.unpack_from(">h6Bi", data, 17)[:6],
                )
                for opcode, data in packets
                if opcode == 12344 and struct.unpack_from(">q", data)[0] in barriers
            )

        def use(actor, source):
            return controller.interact(
                db,
                store,
                actor,
                struct.pack(">qHH", source, 0, 0),
                apply_effects=lambda *_: [],
            )

        locked = controller.collision_projection(selected, completed)
        self.assertTrue(set(barriers.values()) <= locked["blocked"])
        self.assertEqual(
            flags(controller.element_packets(selected, completed)),
            [(uid, (1, 1, 0, 0, 1, 1)) for uid in barriers],
        )
        with self.assertRaises(ApproachUnavailable):
            approach_path(
                geometry,
                returning,
                lambda cell: cell == attack,
                blocked=locked["blocked"],
            )
        with (
            patch.object(controller, "_scope", return_value=(selected, completed)),
            patch.object(
                controller.storage, "record_event", return_value=True
            ) as record,
        ):
            self.assertFalse(use(dict(owner, x=0, y=31, z=-12), 21814)["applied"])
            record.assert_not_called()
            result = use(owner, 21956)
            self.assertEqual(result["step"], "sanctuary-boots-opened")
            completed.add(result["step"])
            self.assertEqual(use(owner, 21956)["packets"], [])
            record.assert_called_once()
        expected = [(uid, (1, 0, 0, 0, 0, 0)) for uid in barriers]
        self.assertEqual(flags(result["packets"]), expected)
        self.assertEqual(
            flags(controller.element_packets(selected, completed)), expected
        )
        for chunk, ids in (((0, 1), {21814}), ((0, 0), {21993, 21994, 21995})):
            self.assertEqual(
                owned_story_dispatch._visible_ids(selected, owner, {chunk}), ids
            )
        movement = controller.collision_projection(selected, completed)
        self.assertTrue(set(barriers.values()) <= movement["opened"])
        path = approach_path(
            geometry,
            returning,
            lambda cell: cell == attack,
            blocked=movement["blocked"] | {(4, 5, 0)},
        )
        self.assertEqual(
            [cell for cell in path if cell in barriers.values()],
            list(barriers.values()),
        )
        after_fight = controller.collision_projection(
            selected, completed | {"sanctuary-amybia-defeated"}
        )
        exit_path = approach_path(
            geometry,
            attack,
            lambda cell: cell == exit_cell,
            blocked=after_fight["blocked"],
        )
        self.assertEqual(exit_path[-1], exit_cell)

    def test_factory_grille_releases_on_arrival_and_rehydrates_on_late_chunk_load(self):
        from wakfu_server import dungeon_runtime_config
        from wakfu_server.application import owned_story_dispatch
        from wakfu_server.actor_approach import approach_path
        from wakfu_server.combat_geometry import prepare_geometry

        def grille(packets):
            return [
                struct.unpack_from(">h6Bi", body, 17)[:6]
                for opcode, body in packets
                if opcode == 12344 and struct.unpack_from(">q", body)[0] == 27090
            ]

        owner = dict(id=7, instance_id=99, map_id=1080, x=0, y=0, z=0)
        db, store = Mock(), Mock()
        store.now.return_value.timestamp.return_value = 1000
        for visit in ("floor", "return"):
            config = json.loads(
                (
                    ROOT / f"nations-brakmar-factory-{visit}-1080.configuration.json"
                ).read_text()
            )
            route = config["route"]
            selected = config["topology"]["owned_story_controller"]
            db.execute.return_value.fetchone.return_value = dict(
                context_route_key=route["key"],
                context_policy_version=1,
                entry_map_id=route["entry_map_id"],
                entry_object_id=route["entry_object_id"],
                entry_destination_id=route["destination_id"],
            )
            completed = set()
            with (
                self.subTest(visit=visit),
                patch.object(controller, "_scope", return_value=(selected, completed)),
                patch.object(
                    dungeon_runtime_config, "pinned_configuration", return_value=config
                ),
                patch.object(controller.storage, "record_event", return_value=True),
                patch.object(mechanics, "executor", return_value=Mock(return_value=[])),
            ):
                self.assertEqual(
                    grille(controller.element_packets(selected, completed)),
                    [(1, 1, 0, 0, 1, 1)],
                )
                self.assertIn(
                    (-30, -4, 0),
                    controller.collision_projection(selected, completed)["blocked"],
                )
                ready = controller.on_world_ready(db, store, owner)
                self.assertEqual(ready["step"], "factory-floor-arrived")
                self.assertEqual(grille(ready["packets"]), [(0, 0, 0, 0, 0, 0)])
                completed.add(ready["step"])
                self.assertEqual(
                    owned_story_dispatch._visible_ids(selected, owner, {(-2, -1)}),
                    {27090},
                )
                self.assertEqual(
                    grille(controller.element_packets(selected, completed)),
                    grille(ready["packets"]),
                )
                movement = controller.collision_projection(selected, completed)
                self.assertIn((-30, -4, 0), movement["opened"])
                path = approach_path(
                    prepare_geometry(config["topology"]["exploration_geometry"]),
                    (-30, -3, 0),
                    lambda cell: cell == (-69, -18, 0),
                    blocked=movement["blocked"],
                )
                self.assertIn((-30, -4, 0), path)

    def test_literal_native_sources_endpoints_costs_and_modes_are_pinned(self):
        links.validate_sources(self.selected, self.native)
        compass = generic_transports.source(980, 25404)
        self.assertEqual(
            (
                compass["map_id"],
                compass["id"],
                compass["destinations"][0]["destination_id"],
            ),
            (980, 25404, 2241),
        )
        target = compass["destinations"][0]
        self.assertEqual((target["item_reference"], target["cyW"]), (0, 0))
        self.assertEqual(target["criterion"], "GetItemQuantity(18722) > 0")
        self.assertEqual(
            links.selected_link(self.selected, self.body(25404, 2241))["requires"],
            ["reef-room5-victory"],
        )
        self.assertEqual(
            links.selected_link(self.selected, self.body(25420, 2249))["requires"],
            ["reef-room6-victory"],
        )
        self.assertIsNone(links.selected_link(self.selected, self.body(25404, 2242)))
        for malformed in (b"", self.body(25404, 2241)[:-1]):
            with (
                self.subTest(malformed=malformed),
                self.assertRaisesRegex(ValueError, "Malformed"),
            ):
                links.selected_link(self.selected, malformed)
        for mode in ((1, 2), (0, 1), (1, 10)):
            with self.subTest(mode=mode), self.assertRaisesRegex(ValueError, "mode"):
                links.selected_link(
                    self.selected,
                    self.body(25404, 2241, flag=mode[0], mode=mode[1]),
                )
        tampered = json.loads(json.dumps(self.native))
        tampered["teleporters"]["25404"]["x"] += 1
        with self.assertRaisesRegex(ValueError, "pinned source"):
            links.validate_sources(self.selected, tampered)

    def test_reef_debris_frees_the_exact_portal_tile_after_each_earned_victory(self):
        objects = {row["id"]: row for row in self.native["objects"]}
        tiles = {}
        for portal, debris in ((25403, 25421), (25404, 25422), (25405, 25423)):
            source = generic_transports.source(980, portal)
            self.assertEqual(source["approach_mask"], 256)
            position = {key: int(objects[debris][key]) for key in "xyz"}
            self.assertEqual(source["approach_positions"], [position])
            self.assertEqual(self.native["programs"][str(debris)]["descriptor_id"], 953)
            tiles[debris] = tuple(position.values())

        def flags(packets):
            return {
                struct.unpack_from(">q", body)[0]: struct.unpack_from(
                    ">h6Bi", body, 17
                )[:6]
                for opcode, body in packets
                if opcode == 12344 and struct.unpack_from(">q", body)[0] in tiles
            }

        completed = {"voyage-stage-3-victory"}
        opened = set()
        store = Mock()
        store.now.return_value.timestamp.return_value = 1000
        for room, released in ((4, {25421}), (5, {25422, 25423})):
            with patch.object(controller.storage, "record_event", return_value=True):
                result = controller._settle(
                    object(),
                    store,
                    dict(id=7, instance_id=99),
                    self.selected,
                    completed,
                    kind="room_victory",
                    reference=room,
                    evidence={},
                    apply_effects=lambda *_: [],
                )
            self.assertEqual(
                flags(result["packets"]),
                {key: (1, 1, 1, 0, 0, 0) for key in released},
            )
            completed.add(result["step"])
            opened.update(released)
            restored = flags(controller.element_packets(self.selected, completed))
            movement = controller.collision_projection(self.selected, completed)
            for key, tile in tiles.items():
                solid = int(key not in opened)
                self.assertEqual(restored[key], (1, 1, 1, 0, solid, solid))
                self.assertEqual(tile in movement["blocked"], bool(solid))
                self.assertEqual(tile in movement["opened"], not solid)
            self.assertIn((109, -43, -6), movement["blocked"])

    def test_required_completed_quest_uses_durable_owner_state(self):
        selected = json.loads(json.dumps(self.selected))
        link = next(
            row for row in selected["native_links"] if row["source_id"] == 25404
        )
        link["requires_completed_quest"] = 3244
        source = generic_transports.source(980, 25404)
        character = self.character(source)
        db = object()
        with (
            patch.object(
                controller, "_scope", return_value=(selected, set(link["requires"]))
            ),
            patch.object(mechanics, "sources", return_value=self.native),
            patch.object(controller, "_settle") as settle,
            patch(
                "wakfu_server.achievements.storage.load_locked",
                side_effect=[{"completed": []}, {"completed": [3244]}],
            ) as load,
        ):
            for reason in ("required quest", "item or world condition"):
                with self.assertRaisesRegex(ValueError, reason):
                    links.travel(
                        db,
                        None,
                        3,
                        "lease",
                        character,
                        self.body(25404, 2241),
                        source_allowed=lambda *_: True,
                        in_fight=lambda _: False,
                    )
            self.assertEqual(load.call_args_list, [((db, 7), {}), ((db, 7), {})])
            settle.assert_not_called()
        link["requires_completed_quest"] = True
        with self.assertRaisesRegex(ValueError, "Invalid or ambiguous"):
            links.declarations(selected)

    def test_internal_compass_requires_real_item_approach_and_finished_room_then_moves(
        self,
    ):
        source = generic_transports.source(980, 25404)
        character = self.character(source)
        body = self.body(25404, 2241)
        events = []
        db = object()
        settle = Mock(
            side_effect=lambda *_a, **_k: events.append(("settle", db))
            or dict(applied=True, packets=[])
        )

        with (
            patch.object(controller, "_scope", return_value=(self.selected, set())),
            patch(
                "wakfu_server.owned_story_mechanics.sources", return_value=self.native
            ),
            patch.object(controller, "_settle", settle),
            patch("wakfu_server.owned_story_mechanics.executor", return_value=object()),
            patch(
                "wakfu_server.owned_story_mechanics.move",
                side_effect=lambda _db, _character, destination, *, direction: events.append(
                    ("move", _db, destination, direction)
                )
                or (123, b"move"),
            ),
        ):
            with self.assertRaisesRegex(ValueError, "blocking encounter"):
                links.travel(
                    db,
                    None,
                    3,
                    "lease",
                    character,
                    body,
                    source_allowed=lambda *_: True,
                    in_fight=lambda _: False,
                )
            settle.assert_not_called()

            with patch.object(
                controller,
                "_scope",
                return_value=(self.selected, {"reef-room5-victory"}),
            ):
                with self.assertRaisesRegex(ValueError, "item or world condition"):
                    links.travel(
                        db,
                        None,
                        3,
                        "lease",
                        character,
                        body,
                        source_allowed=lambda *_: True,
                        in_fight=lambda _: False,
                    )
                settle.assert_not_called()

                # Native source approach is checked independently of quest and item state.
                with self.assertRaisesRegex(ValueError, "original approach"):
                    links.travel(
                        db,
                        None,
                        3,
                        "lease",
                        dict(character, x=character["x"] + 1),
                        body,
                        source_allowed=lambda *_: False,
                        in_fight=lambda _: False,
                    )
                settle.assert_not_called()

                result = links.travel(
                    db,
                    None,
                    3,
                    "lease",
                    self.character(source, item=True),
                    body,
                    source_allowed=lambda actor, actual: (
                        actual["id"] == source["id"]
                        and [actor[k] for k in ("x", "y", "z")]
                        == [source["approach_positions"][0][k] for k in ("x", "y", "z")]
                    ),
                    in_fight=lambda _: False,
                )
        self.assertTrue(result["internal"])
        self.assertEqual([event[0] for event in events], ["settle", "move"])
        self.assertTrue(all(event[1] is db for event in events))

    def test_terminal_external_link_leaves_with_same_db_after_settlement(self):
        source = generic_transports.source(980, 25420)
        character = self.character(source)
        body = self.body(25420, 2249)
        events = []
        db = object()
        with (
            patch.object(
                controller,
                "_scope",
                return_value=(self.selected, {"reef-room6-victory"}),
            ),
            patch(
                "wakfu_server.owned_story_mechanics.sources", return_value=self.native
            ),
            patch.object(
                controller,
                "_settle",
                side_effect=lambda *_a, **_k: events.append(("settle", db))
                or dict(applied=True, packets=[]),
            ),
            patch("wakfu_server.owned_story_mechanics.executor", return_value=object()),
        ):
            with patch(
                "wakfu_server.dungeon_exit._leave",
                side_effect=lambda store, account, generation, identity, **kwargs: events.append(
                    ("leave", kwargs["_db"], kwargs["destination_for"]())
                ),
            ):
                result = links.travel(
                    db,
                    None,
                    3,
                    "lease",
                    character,
                    body,
                    source_allowed=lambda actor, actual: (
                        actual["id"] == source["id"]
                        and [actor[k] for k in ("x", "y", "z")]
                        == [source["approach_positions"][0][k] for k in ("x", "y", "z")]
                    ),
                    in_fight=lambda _: False,
                )
        self.assertFalse(result["internal"])
        self.assertEqual([event[0] for event in events], ["settle", "leave"])
        self.assertIs(events[0][1], db)
        self.assertIs(events[1][1], db)
        self.assertEqual(events[1][2], dict(map_id=986, x=-60, y=0, z=0))

    def test_vessel_present_cryo_gate_releases_only_after_the_past_report(self):
        from wakfu_server import owned_story_resume
        from wakfu_server.application import owned_story_dispatch

        selected = json.loads((ROOT / "zinit-vessel-1121.v2.json").read_text())
        owner = dict(
            id=7, account_id=3, instance_id=99, map_id=1121, x=-14, y=-189, z=0
        )
        db, store = Mock(), Mock()
        store.now.return_value.timestamp.return_value = 1000
        gate = (-14, -190, 0)
        completed = {"vessel-loaded", "cryo-encounter-won"}
        self.assertEqual(
            controller.plan(
                selected,
                completed,
                kind="interactive",
                reference=28031,
                wire_action=0,
            )["id"],
            "cryo-door-inspected",
        )
        completed.update({"cryo-door-inspected", "past-door-open-seen"})
        self.assertIn(
            gate, controller.collision_projection(selected, completed)["blocked"]
        )
        self.assertFalse(controller.element_packets(selected, completed))
        with patch.object(controller.storage, "record_event", return_value=True):
            result = controller._settle(
                db,
                store,
                dict(owner, x=230, y=-66),
                selected,
                completed,
                kind="npc_spoken",
                reference=9874,
                evidence={},
                apply_effects=Mock(return_value=[]),
                publish_hint=False,
            )
        self.assertEqual(result["step"], "past-ullu-archive-debriefed")
        (packet,) = result["packets"]
        self.assertEqual(
            (packet[0], struct.unpack_from(">q", packet[1])[0]), (12344, 28031)
        )
        self.assertEqual(
            struct.unpack_from(">h6Bi", packet[1], 17)[:6], (0, 0, 0, 0, 0, 0)
        )
        db.execute.return_value.fetchone.return_value = dict(
            snapshot=dict(running=[3609], completed=[3608], objectives=[7520, 7521])
        )
        resumed = owned_story_resume.earned_steps(db, selected, owner["id"])
        self.assertIn(28031, owned_story_dispatch._visible_ids(selected, owner))
        self.assertEqual(
            tuple(controller.element_packets(selected, resumed)), (packet,)
        )
        collision = controller.collision_projection(selected, resumed)
        self.assertIn(gate, collision["opened"])
        self.assertNotIn(gate, collision["blocked"])
        self.assertNotIn("present-cryo-crossed", resumed)

    def test_temple_keyed_passages_clear_on_payment_and_restore_from_receipts(self):
        from wakfu_server import owned_object_trials, owned_story_item_gates
        from wakfu_server.application import owned_story_dispatch

        config = json.loads((ROOT / "wild-temple-718.configuration.json").read_text())
        selected = config["topology"]["owned_story_controller"]
        trials = config["topology"]["owned_object_trials"]
        owner = dict(id=7, account_id=3, instance_id=99, map_id=718, x=12, y=-18, z=0)
        completed = {"temple-entered", "air-entry-victory", "air-prison-key-chest"}
        db, store = Mock(), Mock()
        store.now.return_value.timestamp.return_value = 1000

        def flags(packets, identity):
            return [
                struct.unpack_from(">h6Bi", body, 17)[:6]
                for op, body in packets
                if op == 12344 and struct.unpack_from(">q", body)[0] == identity
            ]

        def blocked():
            with (
                patch.object(
                    owned_object_trials, "_scope", return_value=(trials, owner)
                ),
                patch.object(owned_object_trials, "_load_state", return_value={}),
                patch.object(
                    owned_object_trials, "presentation_pending", return_value=False
                ),
                patch("wakfu_server.spatial_native.get_spatial"),
                patch("wakfu_server.spatial_topology.directed_path") as path,
            ):
                self.assertTrue(
                    controller.validate_movement(db, store, owner, {}, config)
                )
                return path.call_args.args[3]

        with (
            patch.object(controller, "_scope", return_value=(selected, completed)),
            patch.object(controller.storage, "record_event", return_value=True),
            patch.object(
                owned_story_item_gates, "failure_packets", return_value=None
            ) as payment,
        ):
            air = (12, -19, 0)
            north = {(x, -21, 0) for x in (-12, -11, -10)}
            south = {(x, 23, 0) for x in (-12, -11, -10)}
            self.assertTrue(({air} | north | south) <= blocked())
            self.assertEqual(
                flags(controller.element_packets(selected, completed), 20662),
                [(1, 1, 1, 0, 1, 1)],
            )
            effects = Mock(return_value=[])
            payment.return_value = [(13411, b"missing key")]
            denied = controller._native_action(
                db, store, owner, 20662, 0, apply_effects=effects
            )
            self.assertFalse(denied["applied"])
            self.assertIn(air, blocked())
            effects.assert_not_called()
            payment.return_value = None
            for identity, expected in (
                (20662, "air-prison-opened"),
                (20681, "artifact-passage-opened"),
            ):
                if identity == 20681:
                    completed.update({"four-gems-passage-opened", "boss-key-collected"})
                    self.assertFalse(north & blocked())
                    self.assertTrue(south <= blocked())
                    owner.update(x=-11, y=22)
                opened = controller._native_action(
                    db, store, owner, identity, 0, apply_effects=effects
                )
                self.assertEqual(opened["step"], expected)
                released = flags(opened["packets"], identity)
                self.assertEqual(released, [(1, 0, 0, 0, 0, 0)])
                completed.add(expected)
                if identity == 20662:
                    owner.update(x=11)
                    self.assertNotIn(air, blocked())
                    self.assertTrue((north | south) <= blocked())
                self.assertIn(
                    identity, owned_story_dispatch._visible_ids(selected, owner)
                )
                self.assertEqual(
                    flags(controller.element_packets(selected, completed), identity),
                    released,
                )
            self.assertFalse(({air} | north | south) & blocked())
            self.assertEqual(effects.call_count, 2)

    def test_temple_fire_totems_keep_the_tool_action_and_release_the_walkway(self):
        from wakfu_server.actor_approach import approach_path, ApproachUnavailable
        from wakfu_server.application import owned_story_dispatch
        from wakfu_server.combat_geometry import prepare_geometry

        config = json.loads((ROOT / "wild-temple-718.configuration.json").read_text())
        selected = config["topology"]["owned_story_controller"]
        geometry = prepare_geometry(config["topology"]["exploration_geometry"])
        owner = dict(id=7, account_id=3, instance_id=99, map_id=718, x=-18, y=-12, z=0)
        totems = {20698, 20699, 20664, 20700}
        cells = {(-19, y, 0) for y in range(-15, -11)}
        tool = mechanics.sources(selected)["programs"]["237"]["groups"][0]
        self.assertEqual(
            (tool["id"], tool["cod"], tool["coe"], tool["cof"]), (264, 17856, 1, False)
        )
        self.assertTrue(totems <= owned_story_dispatch._visible_ids(selected, owner))

        def flags(packets):
            return {
                struct.unpack_from(">q", body)[0]: struct.unpack_from(
                    ">h6Bi", body, 17
                )[:6]
                for op, body in packets
                if op == 12344 and struct.unpack_from(">q", body)[0] in totems
            }

        def cross(collision):
            return approach_path(
                geometry,
                (-18, -12, 0),
                lambda pos: pos == (-30, -15, 0),
                blocked=collision["blocked"],
            )

        before = controller.collision_projection(selected, set())
        self.assertTrue(cells <= before["blocked"])
        with self.assertRaises(ApproachUnavailable):
            cross(before)
        store = Mock()
        store.now.return_value.timestamp.return_value = 1000
        with (
            patch.object(controller.storage, "record_event", return_value=True),
            patch(
                "wakfu_server.owned_story_npcs.actors_before_ready", return_value=None
            ),
        ):
            ready = controller._settle(
                Mock(),
                store,
                owner,
                selected,
                set(),
                kind="world_ready",
                reference=718,
                evidence={},
                apply_effects=Mock(return_value=[]),
            )
        self.assertEqual(ready["step"], "temple-entered")
        expected = dict.fromkeys(totems, (1, 1, 1, 0, 0, 0))
        self.assertEqual(flags(ready["packets"]), expected)
        earned = {"temple-entered"}
        self.assertEqual(flags(controller.element_packets(selected, earned)), expected)
        after = controller.collision_projection(selected, earned)
        self.assertTrue(cells <= after["opened"])
        self.assertIn((12, -19, 0), after["blocked"])
        self.assertTrue(cells.intersection(cross(after)))

    def test_temple_earth_portal_uses_pinned_source_reference(self):
        selected = json.loads((ROOT / "wild-temple-718.json").read_text())
        native = json.loads((ROOT / "wild-temple-718.native.v1.json").read_text())
        source = generic_transports.source(718, 20590)
        character = dict(
            id=7,
            account_id=3,
            map_id=718,
            instance_id=99,
            **{axis: int(source[axis]) for axis in ("x", "y", "z")},
        )
        completed = {"temple-entered"}
        with (
            patch.object(controller, "_scope", return_value=(selected, completed)),
            patch.object(mechanics, "sources", return_value=native),
            patch.object(mechanics, "executor", return_value=Mock()),
            patch.object(mechanics, "move", return_value=(123, b"move")) as move,
            patch.object(
                controller, "_settle", return_value=dict(applied=True, packets=[])
            ) as settle,
        ):
            result = links.travel(
                object(),
                None,
                3,
                "lease",
                character,
                self.body(20590, 1438),
                source_allowed=lambda *_: True,
                in_fight=lambda _: False,
            )
        self.assertTrue(result["internal"])
        self.assertEqual(settle.call_args.kwargs["reference"], 20590)
        self.assertEqual(
            controller.plan(selected, completed, kind="native_travel", reference=20590)[
                "id"
            ],
            "earth-passage-one",
        )
        self.assertEqual(move.call_args.args[2], [-66, 13, 0])

    def test_eligible_cinematic_continuation_begins_after_settlement_before_leave(self):
        from wakfu_server import owned_story_mechanics as mechanics
        from wakfu_server.achievements import storage
        from wakfu_server import owned_cinematic_continuations

        selected = dict(
            self.selected,
            cinematic_continuation={"path": "reviewed-continuation.json"},
        )
        source = generic_transports.source(980, 25420)
        character = self.character(source)
        body = self.body(25420, 2249)
        db, store = object(), object()
        state = dict(running=[], completed=[2170])
        continuation = dict(id="reviewed-continuation")
        events = []
        settle = Mock(
            side_effect=lambda *_args, **_kwargs: events.append(("settle", db))
            or dict(applied=True, packets=[])
        )

        def begin(actual_db, actual_store, *_args, **_kwargs):
            events.append(("begin", actual_db, actual_store))

        with (
            patch.object(
                controller, "_scope", return_value=(selected, {"reef-room6-victory"})
            ),
            patch(
                "wakfu_server.owned_story_mechanics.sources", return_value=self.native
            ),
            patch.object(mechanics, "executor", return_value=object()),
            patch.object(controller, "_settle", settle),
            patch("wakfu_server.maps.dungeon_criteria.evaluate", return_value=True),
            patch.object(storage, "load_locked", return_value=state),
            patch.object(
                owned_cinematic_continuations, "policy", return_value=continuation
            ),
            patch.object(
                owned_cinematic_continuations, "recognizes", return_value=True
            ),
            patch.object(
                owned_cinematic_continuations, "eligible", return_value=True
            ) as eligible,
            patch.object(owned_cinematic_continuations, "begin", side_effect=begin),
            patch("wakfu_server.dungeon_exit._leave") as leave,
        ):
            result = links.travel(
                db,
                store,
                3,
                "lease",
                character,
                body,
                source_allowed=lambda *_: True,
                in_fight=lambda _: False,
            )

        self.assertFalse(result["internal"])
        self.assertEqual([event[0] for event in events], ["settle", "begin"])
        self.assertIs(events[0][1], db)
        self.assertIs(events[1][1], db)
        self.assertIs(events[1][2], store)
        eligible.assert_called_once_with(continuation, state)
        leave.assert_not_called()

    def test_cave_987_native_room_roster_binds_real_ordered_actors_and_positions(self):
        path = ROOT / "zinit-cult-cave-987.configuration.json"
        config = json.loads(path.read_text())
        selected = config["topology"]["owned_story_controller"]
        compiled_room = config["compiled_plan"]["rooms"][2]
        roster = [
            dict(
                ref_id=row["ref_id"],
                count=row["count"],
                min_level=row["native_min_level"],
                max_level=row["native_max_level"],
            )
            for row in compiled_room["monsters"]
        ]
        run = dict(
            status="active",
            current_room=3,
            instance_id=919,
            rooms=[dict(order=3, monsters=roster)],
        )
        scene = config["topology"]["rooms"][2]["encounter_scene"]
        cells = list(map(tuple, config["topology"]["rooms"][2]["cells"]))
        members = room_members(
            run,
            asset_map_id=987,
            anchor=config["topology"]["rooms"][2]["anchor"],
            geometry={"cells": cells},
            group_id=999,
            select_level=lambda native, frozen: frozen["min_level"],
            fixed_actor_placements=scene["fixed_actor_placements"],
        )
        self.assertEqual(
            [(row["ref"], row["level"]) for row in members],
            [(2881, 20), *[(2876, 20)] * 6],
        )
        expected_positions = [
            tuple(row["cell"]) for row in scene["fixed_actor_placements"]
        ]
        self.assertEqual(
            [(row["x"], row["y"], row["z"]) for row in members],
            expected_positions,
        )
        from wakfu_server.combat_fixed_actor_placement import world_placement

        self.assertEqual(
            [world_placement(member) for member in members],
            scene["fixed_actor_placements"],
        )

        db = Mock()
        db.execute.return_value.fetchone.return_value = dict(
            members=list(members), status="available", asset_map_id=987
        )
        native = json.loads((ROOT / "zinit-cult-cave-987.native.v1.json").read_text())
        effect = next(
            effect
            for step in selected["steps"]
            for effect in step["effects"]
            if effect.get("event") == 16039
        )
        with patch.object(mechanics, "sources", return_value=native):
            arguments = mechanics._arguments(
                db, dict(id=369, instance_id=919), effect, selected
            )
        self.assertEqual(arguments, [0, *(row["id"] for row in members)])

    def test_compiler_selects_foreign_branch_from_dual_native_source(self):
        encounters = json.loads((ROOT / "zinit-reef-980.encounters.json").read_text())
        exploration = json.loads((ROOT / "zinit-reef-980.exploration.json").read_text())
        native_rows = {
            (row["map_id"], row["id"]): row for row in generic_transports._CATALOG
        }
        entry_source = native_rows[(980, 25420)]
        entry = next(
            row for row in entry_source["destinations"] if row["destination_id"] == 2254
        )
        manifest = dict(
            schema="owned-story-instance-v1",
            id="zinit-reef-980-dual-exit-test",
            version=1,
            map_id=980,
            entry=dict(map_id=980, object_id=25420, destination_id=2254),
            native_entry_criterion=entry["criterion"],
            native_entry_payment=dict(reference=0, quantity=0),
            exit_sources=[dict(source_id=25401, destination_id=2255)],
            provenance="Focused dual-destination compiler regression",
        )
        compiled = compile_story(
            manifest,
            controller=self.selected,
            encounters=encounters,
            geometry=published_geometry(980),
            exploration=exploration,
            sources=native_rows,
            monster=reference,
        )
        exits = compiled["topology"]["native_story_exits"]
        self.assertEqual(
            [(row["source_id"], row["destination_id"]) for row in exits],
            [(25401, 2255)],
        )


if __name__ == "__main__":
    unittest.main()
