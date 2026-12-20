"""Bovis physical stages preserve actual combat and separate native outcomes."""

from copy import deepcopy
from contextlib import nullcontext
import json
from pathlib import Path
import struct
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wakfu_server import owned_story_controller as controller, owned_story_mechanics
from wakfu_server import combat_mission_allies
from wakfu_server.achievements import combat_missions

ROOT = Path(__file__).parents[1] / "wakfu_server"
PROFILE = ROOT / "maps/owned_story_profiles/bovis-lair-1002.json"


class BovisLairStoryTests(unittest.TestCase):
    def setUp(self):
        self.profile = json.loads(PROFILE.read_text())

    def test_native_scenes_and_actual_door_zone_are_pinned(self):
        selected = controller.policy(
            dict(topology=dict(owned_story_controller=self.profile))
        )
        native = owned_story_mechanics.sources(selected)
        self.assertEqual(
            native["scenes"]["16267"],
            dict(argument_count=4, duration_ms=51500, callback=16267),
        )
        self.assertEqual(native["scenes"]["16296"]["callback"], 16296)
        self.assertEqual(native["scenes"]["16161"]["callback"], 2)
        self.assertEqual(native["interaction_approaches"]["25581"], [[5, -14, 0]])
        zone = next(row for row in native["objects"] if row["id"] == 25602)
        self.assertEqual(zone["type"], "ZoneTrigger")

    def test_bridge_releases_both_door_and_hand_only_after_victory(self):
        from wakfu_server.actor_approach import ApproachUnavailable, approach_path
        from wakfu_server.combat_geometry import prepare_geometry

        geometry = prepare_geometry(
            json.loads(PROFILE.with_suffix(".exploration.json").read_text())
        )
        completed = {
            "bovis-lair-explored",
            "bovis-first-group-registered",
            "bovis-door-opened",
            "bovis-first-intro-finished",
            "bovis-room1-admitted",
        }

        def flags(packets):
            return {
                struct.unpack_from(">q", body)[0]: struct.unpack_from(
                    ">h6Bi", body, 17
                )[:6]
                for opcode, body in packets
                if opcode == 12344
            }

        def cross_bridge():
            movement = controller.collision_projection(self.profile, completed)
            return approach_path(
                geometry,
                (5, -14, 0),
                lambda cell: cell == (12, -14, 0),
                blocked=movement["blocked"],
            )

        before = flags(controller.element_packets(self.profile, completed))
        self.assertNotIn(25581, before)  # Retain the native interactive hand.
        self.assertEqual(before[25596], (1, 1, 0, 0, 1, 1))
        with self.assertRaises(ApproachUnavailable):
            cross_bridge()

        store = Mock()
        store.now.return_value.timestamp.return_value = 1000
        with patch.object(controller.storage, "record_event", return_value=True):
            result = controller._settle(
                object(),
                store,
                dict(id=7, instance_id=99),
                self.profile,
                completed,
                kind="room_victory",
                reference=1,
                evidence=dict(fight_id=3131),
                apply_effects=lambda *_: [],
            )
        self.assertEqual(flags(result["packets"])[25581], (0, 0, 0, 0, 0, 0))
        completed.add(result["step"])
        restored = flags(controller.element_packets(self.profile, completed))
        self.assertEqual(restored[25581], (0, 0, 0, 0, 0, 0))
        self.assertEqual(restored[25596], (0, 1, 0, 0, 0, 0))
        self.assertEqual(restored[25599], (1, 1, 0, 0, 1, 1))
        self.assertEqual(cross_bridge(), tuple((x, -14, 0) for x in range(5, 13)))

    def test_mimi_scene_fires_on_a_validated_walk_through_the_zone(self):
        from wakfu_server.application import owned_story_dispatch

        native = owned_story_mechanics.sources(self.profile)
        trigger = next(row for row in native["objects"] if row["id"] == 25602)
        character = dict(id=7, map_id=1002, instance_id=99, x=32, y=-15, z=0)
        connection = SimpleNamespace(owned_story_active=True)
        session = SimpleNamespace(
            state=SimpleNamespace(character=character, connection=connection),
            runtime=SimpleNamespace(),
        )
        # The client extended an earlier walk ending on x=31 by one tile.
        cells = [dict(x=x, y=-15, z=0) for x in range(27, 33)]
        owned_story_dispatch.arm_movement(session, cells[:-1])
        owned_story_dispatch.arm_movement(session, cells)
        cells[3]["y"] = 0
        path = connection.owned_story_arrival["path"]
        self.assertEqual(path, tuple((x, -15, 0) for x in range(27, 33)))
        completed = {"bovis-room2-victory"}

        def observe(route, source=trigger, progress=completed, profile=self.profile):
            return controller.movement_zone(profile, progress, [source], route)

        self.assertEqual(observe(path), 25602)
        self.assertEqual(observe(path[:-1]), 25602)
        self.assertIsNone(observe(path[3:]))  # Leaving from inside is not entry.
        self.assertIsNone(observe(path, progress=set()))
        self.assertIsNone(observe(path, source=dict(trigger, type="PositionTrigger")))
        mixed = deepcopy(self.profile)
        step = next(
            row for row in mixed["steps"] if row["id"] == "bovis-mimi-confrontation"
        )
        step["effects"].append(
            dict(kind="quest_objective", quest_id=2711, objective_id=5346)
        )
        self.assertIsNone(observe(path, profile=mixed))

        store = Mock()
        store.now.return_value.timestamp.return_value = 1000
        apply = Mock(return_value=[])
        with (
            patch.object(controller, "_scope", return_value=(self.profile, completed)),
            patch.object(
                controller.storage, "record_event", return_value=True
            ) as record,
        ):
            with self.assertRaisesRegex(ValueError, "actual native arrival"):
                controller.on_zone_trigger(
                    object(),
                    store,
                    character,
                    25602,
                    accepted_path=path[:-1],
                    apply_effects=apply,
                )
            result = controller.on_zone_trigger(
                object(),
                store,
                character,
                25602,
                accepted_path=path,
                apply_effects=apply,
            )
        apply.assert_called_once()
        record.assert_called_once()
        self.assertEqual(apply.call_args.args[-1][0]["event"], 16296)
        self.assertEqual(
            record.call_args.args[-1]["evidence"],
            dict(object_id=25602, position=[30, -15, 0], endpoint=[32, -15, 0]),
        )
        completed.add(result["step"])
        self.assertIsNone(observe(path))

    def test_mimi_intro_defers_and_then_releases_the_same_automatic_group(self):
        from wakfu_server import (
            dungeon_runtime,
            owned_story_admission,
            owned_story_encounters,
        )
        from wakfu_server.application import owned_story_dispatch

        configuration = json.loads(
            PROFILE.with_suffix(".configuration.json").read_text()
        )
        room1, _, room3, _ = configuration["topology"]["rooms"]
        owner = dict(id=7, account_id=2, instance_id=99, map_id=1002, x=32, y=-15, z=0)
        completed = {"bovis-lair-explored", "bovis-room2-victory"}
        members = [
            dict(id=-11, ref=3840, x=36, y=-10, z=2),
            dict(id=-12, ref=3841, x=35, y=-10, z=0),
        ]
        group = dict(
            group_id=88,
            room_order=3,
            asset_map_id=1002,
            status="available",
            members=members,
            replay=True,
        )
        db, store = Mock(), Mock()
        store.connection.side_effect = lambda: nullcontext(db)
        store.character.return_value = owner
        db.execute.return_value.fetchall.return_value = [dict(id=7, account_id=2)]
        runtime = SimpleNamespace(
            STORE=store,
            COMBAT_GROUPS=SimpleNamespace(store=store),
            WORLD=Mock(),
            owned_scene_spawn_group=Mock(return_value=b"pair"),
        )
        state = SimpleNamespace(
            character=owner,
            account_id=2,
            generation="lease",
            connection=SimpleNamespace(),
            loaded=True,
            fight=None,
            spectator_session=None,
            pending_guardian_attack=None,
        )
        session = SimpleNamespace(state=state, runtime=runtime)
        snapshots = [dict(key=(1002, 99, 88)), dict(key=(1002, 99, 89))]
        with (
            patch.object(controller, "_scope", return_value=(self.profile, completed)),
            patch.object(
                owned_story_dispatch, "_configuration", return_value=configuration
            ),
            patch.object(dungeon_runtime, "ensure_current_room", return_value=group),
            patch("wakfu_server.combat_terrain.map_geometry", return_value={}),
            patch.object(
                owned_story_admission, "observe_room_available", return_value=[]
            ),
        ):

            def can_spawn(room):
                return owned_story_encounters.can_spawn(
                    db, runtime.COMBAT_GROUPS, 99, configuration, room
                )

            self.assertTrue(can_spawn(room1))  # 16166 needs the original four IDs.
            self.assertFalse(can_spawn(room3))
            completed.add("bovis-mimi-confrontation")
            self.assertFalse(can_spawn(room3))
            db.execute.return_value.fetchone.return_value = dict(group_id=88)
            self.assertEqual(
                owned_story_encounters.visible_bovis_groups(db, 99, snapshots),
                snapshots[1:],
            )
            completed.add("bovis-mimi-intro-finished")
            self.assertTrue(can_spawn(room3))
            db.execute.return_value.fetchone.return_value = None
            self.assertEqual(
                owned_story_encounters.visible_bovis_groups(db, 99, snapshots),
                snapshots,
            )
            db.execute.return_value.fetchone.return_value = group
            for replay in (False, True):
                group["replay"] = replay
                runtime.WORLD.reset_mock()
                state.pending_guardian_attack = None
                owned_story_dispatch.refresh_group(
                    session, settled_step="bovis-mimi-intro-finished"
                )
                self.assertEqual(state.owned_story_ambush_admission["group_id"], 88)
                self.assertEqual(
                    state.pending_guardian_attack,
                    struct.pack(">qiihB", -11, 36, -10, 2, 0),
                )
                group["replay"] = True
                owned_story_dispatch.refresh_group(session)
                runtime.WORLD.emit_location.assert_called_once_with(
                    1002, 99, 12608, b"pair"
                )

    def test_first_door_and_mimi_scene_never_grant_rescue_or_boss_credit(self):
        steps = {row["id"]: row for row in self.profile["steps"]}
        for identity in [
            "bovis-lair-explored",
            "bovis-door-opened",
            "bovis-first-intro-finished",
            "bovis-mimi-confrontation",
            "bovis-mimi-intro-finished",
        ]:
            self.assertFalse(
                any(
                    effect.get("quest_id") in (2711, 2720)
                    for effect in steps[identity]["effects"]
                )
            )
        self.assertIsNone(
            controller.plan(self.profile, set(), kind="scenario_complete", reference=2)
        )
        self.assertIsNone(
            controller.plan(
                self.profile,
                {"bovis-lair-explored"},
                kind="zone_trigger",
                reference=25602,
            )
        )
        self.assertIsNone(
            controller.plan(
                self.profile,
                set(steps) - {"bovis-mimi-rescued"},
                kind="scenario_complete",
                reference=16159,
            )
        )

    def test_rescue_and_final_capture_require_their_real_separate_victories(self):
        steps = {row["id"]: row for row in self.profile["steps"]}
        rescue = steps["bovis-mimi-rescue-outcome"]
        capture = steps["bovis-capture-outcome"]
        self.assertEqual(rescue["requires"], ["bovis-mimi-rescued"])
        self.assertEqual(steps["bovis-mimi-rescued"]["kind"], "room_victory")
        self.assertEqual(steps["bovis-mimi-rescued"]["reference"], 3)
        self.assertEqual(capture["requires"], ["bovis-boss-defeated"])
        self.assertEqual(steps["bovis-boss-defeated"]["kind"], "room_victory")
        self.assertEqual(steps["bovis-boss-defeated"]["reference"], 4)
        self.assertEqual(
            capture["effects"],
            [dict(kind="quest_objective", quest_id=2720, objective_id=5358)],
        )
        self.assertFalse(
            any(
                effect["kind"] == "reviewed_item_grant"
                for row in self.profile["steps"]
                for effect in row["effects"]
            )
        )

    def test_mimi_admission_is_exactly_scoped_to_original_team_and_bovis(self):
        character = dict(id=7, account_id=2, map_id=1002, instance_id=99)
        for room, refs in [(3, (3840, 3841)), (3, (3840, 3841, 3842)), (4, (3845,))]:
            members = [
                dict(id=-100 - index, ref=ref, x=index, y=0, z=0)
                for index, ref in enumerate(refs)
            ]
            admission = combat_mission_allies.admit(
                character, members, policy=combat_mission_allies.BOVIS_POLICY, room=room
            )
            policy = combat_mission_allies.validate(admission, character, members)
            self.assertEqual(policy["helpers"], (("mimi", 3854, 25, "player", "self"),))
            if 3842 in refs:
                # Both formations are valid independently. A frozen admission
                # cannot downgrade to the old two-trainer formation.
                with self.assertRaises(ValueError):
                    combat_mission_allies.validate(admission, character, members[:-1])
                with self.assertRaises(ValueError):
                    combat_mission_allies.admit(
                        character,
                        members,
                        policy=combat_mission_allies.BOVIS_POLICY,
                        room=4,
                    )
            changed = deepcopy(members)
            changed[0]["ref"] = 735
            with self.assertRaises(ValueError):
                combat_mission_allies.validate(admission, character, changed)
        with self.assertRaises(ValueError):
            combat_mission_allies.admit(
                dict(character, instance_id=0),
                members,
                policy=combat_mission_allies.BOVIS_POLICY,
                room=4,
            )

    def test_level_23_victory_is_an_explicit_existing_combat_archetype(self):
        publication = json.loads(
            (
                ROOT / "achievements/combat_mission_profiles/bovis-level-victory.json"
            ).read_text()
        )
        raw = json.loads(
            (
                Path(__file__).with_name("fixtures") / "native_bovis_story.json"
            ).read_text()
        )
        native = next(row for row in raw if row["d"] == 2710)
        (rule,) = combat_missions.validate(publication, {2710: native})
        self.assertEqual(
            (rule["kind"], rule["minimum_level"], rule["acceptance"]),
            ("victory", 23, "explicit"),
        )
        from wakfu_server.achievements.combat_mission_activation import _level_matches

        self.assertFalse(_level_matches(rule, {"level": 22}))
        self.assertTrue(_level_matches(rule, {"level": 23}))
        self.assertEqual(rule["objective_id"], 5359)

    def test_miauz_v2_is_an_original_passive_target_only_in_the_room_three_trio(self):
        from wakfu_server import dungeon_encounters, dungeon_runtime_config, monsters
        from wakfu_server import owned_story_encounters as encounters
        from wakfu_server.combat_geometry import published_geometry
        from wakfu_server.combat_terrain import map_geometry
        from wakfu_server.combat_encounter_scene_policy import declared_spawn_cells

        document = json.loads(
            (PROFILE.parent / "bovis-lair-1002-encounters.v2.json").read_text()
        )
        configuration = json.loads(
            PROFILE.with_suffix(".configuration.v2.json").read_text()
        )
        legacy = json.loads(PROFILE.with_suffix(".configuration.json").read_text())
        self.assertEqual(configuration["route"], legacy["route"])
        self.assertEqual(
            configuration["topology"]["owned_story_controller"],
            legacy["topology"]["owned_story_controller"],
        )
        geometry = published_geometry(1002)
        exploration = configuration["topology"]["exploration_geometry"]
        compiled, topology = encounters.compile_rooms(
            document,
            geometry=geometry,
            exploration=exploration,
            monster=monsters.reference,
        )
        self.assertEqual(compiled, configuration["compiled_plan"]["rooms"])
        room = topology[2]
        self.assertEqual(room, configuration["topology"]["rooms"][2])
        self.assertEqual(
            room["encounter_scene"], legacy["topology"]["rooms"][2]["encounter_scene"]
        )
        dungeon_runtime_config.require_monster_admission(configuration)
        roster = [
            dict(
                ref_id=row["ref_id"],
                count=row["count"],
                role=row["role"],
                min_level=row["native_min_level"],
                max_level=row["native_max_level"],
            )
            for row in compiled[2]["monsters"]
        ]
        cells = set(map(tuple, room["cells"]))
        terrain = map_geometry(1002)
        section = dict(
            terrain,
            cells=tuple(cells),
            edges=tuple(
                (a, b)
                for a, b in terrain["edges"]
                if tuple(a) in cells and tuple(b) in cells
            ),
        )
        members = dungeon_encounters.roster_members(
            99,
            roster,
            asset_map_id=1002,
            anchor=room["anchor"],
            geometry=section,
            group_id=88,
            configuration=configuration,
            room_order=3,
            player_slots=6,
            occupied=declared_spawn_cells(room["encounter_scene"]),
            select_level=dungeon_runtime_config.level_selector(
                configuration, room_order=3
            ),
        )
        self.assertEqual([row["ref"] for row in members], [3840, 3841, 3842])
        self.assertEqual(len({(row["x"], row["y"], row["z"]) for row in members}), 3)
        native = monsters.reference(3842)
        self.assertFalse(native["native_abilities"])
        self.assertFalse(encounters.passive_target_admission(legacy, 3, 3842, native))
        self.assertFalse(
            encounters.passive_target_admission(configuration, 2, 3842, native)
        )
        with self.assertRaisesRegex(ValueError, "Miauz"):
            encounters.passive_target_admission(
                configuration, 3, 3842, dict(native, native_abilities=[1])
            )
        document["rooms"][2]["monsters"][2]["count"] = 2
        with self.assertRaisesRegex(ValueError, "inert combat target"):
            encounters.compile_rooms(
                document,
                geometry=geometry,
                exploration=exploration,
                monster=monsters.reference,
            )

    def test_explicit_altitudes_keep_original_pillar_floor_without_inventing_cells(
        self,
    ):
        from wakfu_server import monsters
        from wakfu_server.combat_geometry import published_geometry
        from wakfu_server.owned_story_encounters import compile_rooms

        directory = PROFILE.parent
        document = json.loads(
            (directory / "bovis-lair-1002-encounters.json").read_text()
        )
        exploration = json.loads(
            (directory / "bovis-lair-1002.exploration.json").read_text()
        )
        geometry = published_geometry(1002)
        _, topology = compile_rooms(
            document,
            geometry=geometry,
            exploration=exploration,
            monster=monsters.reference,
        )
        cells = {tuple(point) for room in topology for point in room["cells"]}
        native = owned_story_mechanics.sources(self.profile)
        pillars = {
            (int(row["x"]), int(row["y"]), int(row["z"]))
            for row in native["objects"]
            if 25524 <= row["id"] <= 25542
        }
        self.assertEqual(len(pillars), 19)
        self.assertTrue(pillars <= cells)
        self.assertTrue(cells <= set(geometry.cells))
        malformed = deepcopy(document)
        malformed["rooms"][0]["altitudes"] = [0, True]
        with self.assertRaisesRegex(ValueError, "altitude layers"):
            compile_rooms(
                malformed,
                geometry=geometry,
                exploration=exploration,
                monster=monsters.reference,
            )

    def test_native_team_assignment_follows_real_mimi_helper_assembly(self):
        from wakfu_server import monsters
        from wakfu_server import combat_encounter_roles as roles
        from wakfu_server.combat_encounter_scene_helpers import (
            prepare_scene_roster,
            validated_manifest,
        )

        rows = json.loads(
            (PROFILE.parent / "bovis-lair-1002.roles.v2.json").read_text()
        )["roles"]
        by_scope = {
            (row["map_id"], tuple(row["monster_references"])): row["policy"]
            for row in rows
        }
        by_policy = {
            row["policy"]: roles.EncounterRoles(
                **dict(
                    {k: v for k, v in row.items() if k != "schema"},
                    monster_references=tuple(row["monster_references"]),
                )
            )
            for row in rows
        }
        character = dict(
            id=7,
            account_id=2,
            level=23,
            breed=19,
            map_id=1002,
            instance_id=99,
            x=31,
            y=-15,
            z=0,
        )
        originals = tuple(
            monsters.owned_instance(
                ref,
                26,
                -100 - index,
                map_id=1002,
                instance_id=99,
                x=34 + index,
                y=-13,
                z=0,
            )
            for index, ref in enumerate((3840, 3841, 3842))
        )
        with (
            patch.object(
                roles,
                "_active_policy",
                side_effect=lambda map_id, refs: by_scope.get((map_id, refs)),
            ),
            patch.object(roles, "_version", side_effect=by_policy.__getitem__),
            patch(
                "wakfu_server.combat_encounter_scene_helpers._cells",
                return_value=[(36, -8, 0)],
            ),
            patch("wakfu_server.npc_actor_identity.allocate_block", return_value=900),
        ):
            for version, members in ((1, originals[:2]), (2, originals)):
                with self.subTest(version=version):
                    admission = combat_mission_allies.admit(
                        character,
                        members,
                        policy=combat_mission_allies.BOVIS_POLICY,
                        room=3,
                    )
                    roster, manifest = prepare_scene_roster(
                        SimpleNamespace(connection=lambda: nullcontext(None)),
                        character,
                        members,
                        mission_allies=admission,
                    )
                    self.assertEqual(roster[-1]["ref"], 3854)
                    self.assertFalse(
                        validated_manifest(manifest)["helpers"][0]["reward_eligible"]
                    )
                    assigned = roles.role_assignment(
                        1002, [row["ref"] for row in roster]
                    )
                    self.assertEqual((assigned.player_team, assigned.npc_team), (1, 0))
                    self.assertEqual(
                        assigned.policy, f"wakemu-bovis-room3-player1-npc0-v{version}"
                    )
                    self.assertEqual(
                        roles.roles_from_record(assigned.record()), assigned
                    )

    def test_physical_reentry_offer_keeps_exact_native_route_without_progress_grants(
        self,
    ):
        from wakfu_server import generic_transports, owned_physical_offers

        config = json.loads(
            (PROFILE.parent / "bovis-lair-1002.configuration.json").read_text()
        )
        source = generic_transports.source(1134, 25510)
        offer = owned_physical_offers._declaration(config, source)
        self.assertIsNotNone(offer)
        self.assertEqual((offer["source_id"], offer["destination_id"]), (25510, 2260))
        self.assertEqual(offer["label"], "Enter Bovis's Lair")
        changed = deepcopy(config)
        changed["version"] += 1
        self.assertIsNone(owned_physical_offers._declaration(changed, source))
        v2 = json.loads(PROFILE.with_suffix(".configuration.v2.json").read_text())
        updated = owned_physical_offers._declaration(v2, source)
        self.assertEqual(updated["policy_version"], 2)
        self.assertEqual(updated["label"], offer["label"])
        self.assertTrue(owned_physical_offers.placement(owned_physical_offers._row(v2)))
        self.assertIsNone(
            owned_physical_offers._declaration(config, dict(source, id=25511))
        )

    def test_room_one_native_pillars_flow_from_sealed_scene_into_glyph_constructors(
        self,
    ):
        from wakfu_server.combat_encounter_scene_policy import (
            prepare_scene,
            arena_scene,
        )
        from wakfu_server.combat_encounter_glyph_bootstrap import (
            prepare_declared_glyphs,
        )
        from wakfu_server.combat_effect_area import native_effect_areas
        from wakfu_server.combat_geometry import published_geometry

        encounter_path = PROFILE.parent / "bovis-lair-1002-encounters.json"
        room = json.loads(encounter_path.read_text())["rooms"][0]
        descriptor = room["encounter_scene"]
        geometry = published_geometry(1002)
        room_cells = tuple(geometry.cells)
        scope = dict(
            map_id=1002,
            instance_id=99,
            group_id=288,
            room_order=1,
            policy_version=1,
            route_key="bovis-room-1",
            evidence_hashes={},
        )
        record = prepare_scene(descriptor, scope=scope, room_cells=room_cells)
        glyph_xy = {
            tuple(row["cell"][:2]) for row in descriptor["native_initial_glyphs"]
        }
        positions, used_xy = [], set(glyph_xy)
        for cell in sorted(room_cells):
            xy = tuple(cell[:2])
            if cell[2] == 0 and xy not in used_xy:
                positions.append(tuple(cell))
                used_xy.add(xy)
            if len(positions) == 5:
                break
        self.assertEqual(len(positions), 5)
        character = dict(
            id=7,
            account_id=2,
            map_id=1002,
            instance_id=99,
            x=positions[0][0],
            y=positions[0][1],
            z=positions[0][2],
        )
        members = [
            dict(
                id=-7 - index,
                ref=ref,
                x=positions[index + 1][0],
                y=positions[index + 1][1],
                z=positions[index + 1][2],
            )
            for index, ref in enumerate((3774, 3774, 3234, 3234))
        ]
        selected = dict(
            map_id=1002,
            instance_id=99,
            validated_cells=list(room_cells),
            native_border_cells=(),
        )
        attached = arena_scene(record, selected, character, members)
        self.assertEqual(len(attached["native_initial_glyphs"]), 4)
        self.assertEqual(
            attached["native_initial_glyph_policy"], descriptor["policy_id"]
        )
        self.assertEqual(
            attached["native_initial_glyph_authority"], descriptor["authority"]
        )
        self.assertEqual(
            attached["native_initial_glyph_source_url"], descriptor["source_uri"]
        )

        from wakfu_server.combat_state import Actor, Fight
        from wakfu_server.combat_actor_snapshot import native_actor_catalog

        catalog = native_actor_catalog()
        radius = catalog["default_actor_radius"]
        actors = [Actor(7, 0, positions[0], 100, 6, 3, 10, 20)]
        actors[0].controlled = True
        actors[0].physical_radius = radius
        for member, level in zip(members, (16, 16, 12, 12)):
            profile = catalog["npc_profiles"][str(member["ref"])]
            actor = Actor(
                member["id"],
                1,
                tuple(member[k] for k in ("x", "y", "z")),
                100,
                6,
                3,
                10,
                level,
            )
            actor.controlled = False
            actor.physical_radius = profile["physical_radius"]
            actors.append(actor)
        fight = Fight(
            100,
            actors,
            set(room_cells),
            {
                0: {positions[0]},
                1: {tuple(member[k] for k in ("x", "y", "z")) for member in members},
            },
        )
        role_record = SimpleNamespace(
            map_id=1002,
            player_team=0,
            npc_team=1,
            monster_references=(3234, 3234, 3774, 3774),
        )
        with patch(
            "wakfu_server.combat_encounter_roles.assigned_roles",
            return_value=role_record,
        ):
            constructors = prepare_declared_glyphs(
                fight, attached, 1000, native_effect_areas()
            )
        self.assertEqual(
            [row["reference"] for row in constructors],
            [row["reference"] for row in descriptor["native_initial_glyphs"]],
        )
        self.assertTrue(
            all(row["policy"] == descriptor["policy_id"] for row in constructors)
        )
        self.assertTrue(
            all(row["authority"] == descriptor["authority"] for row in constructors)
        )
        self.assertTrue(
            all(row["source_url"] == descriptor["source_uri"] for row in constructors)
        )

        self.assertIs(arena_scene(None, selected, character, members), selected)
        explicit = dict(selected, native_initial_glyph_policy="")
        explicit_attached = arena_scene(record, explicit, character, members)
        self.assertEqual(explicit_attached["native_initial_glyph_policy"], "")
        with self.assertRaises(ValueError):
            prepare_declared_glyphs(
                fight, explicit_attached, 1000, native_effect_areas()
            )
        changed = deepcopy(record)
        changed["descriptor"]["authority"] += " altered"
        with self.assertRaisesRegex(ValueError, "source changed"):
            arena_scene(changed, selected, character, members)

    def test_actual_wild_estate_cask_scenes_derive_missing_glyph_policy_alias(self):
        from wakfu_server.combat_encounter_scene_policy import (
            prepare_scene,
            arena_scene,
        )
        from wakfu_server.combat_encounter_glyph_bootstrap import (
            prepare_declared_glyphs,
        )

        profiles = ROOT / "maps/owned_story_profiles"
        sources = json.loads(
            (
                Path(__file__).parents[2]
                / ".runtime/quest-archetypes/wild-beer-native-records.json"
            ).read_text()
        )
        definitions = {
            row["record_key"]: row["payload"]
            for row in sources
            if row["collection"] == "areas"
        }
        cases = [
            ("wild-estate-cure-720", 720, "wild-estate-cure-720-encounters.json", 1),
            (
                "wild-estate-excavation-717",
                717,
                "wild-estate-excavation-717-encounters.json",
                1,
            ),
            (
                "wild-estate-excavation-717",
                717,
                "wild-estate-excavation-717-encounters.json",
                2,
            ),
            (
                "wild-estate-excavation-717",
                717,
                "wild-estate-excavation-717-encounters.json",
                3,
            ),
        ]
        with (
            patch(
                "wakfu_server.combat_environment_participant_footprints.participant_footprints",
                return_value=(),
            ),
            patch(
                "wakfu_server.combat_environment_participant_footprints.verified_participant_cells",
                return_value=frozenset(),
            ),
        ):
            for instance_id, map_id, filename, order in cases:
                with self.subTest(instance=instance_id, order=order):
                    source_doc = json.loads((profiles / filename).read_text())
                    room = next(
                        row for row in source_doc["rooms"] if row["order"] == order
                    )
                    descriptor = room["encounter_scene"]
                    exploration = json.loads(
                        (profiles / f"{instance_id}.exploration.json").read_text()
                    )
                    cells = tuple(
                        tuple(cell)
                        for cell in exploration["cells"]
                        if room["bounds"][0] <= cell[0] <= room["bounds"][2]
                        and room["bounds"][1] <= cell[1] <= room["bounds"][3]
                        and cell[2] == room["z"]
                    )
                    record = prepare_scene(
                        descriptor,
                        scope=dict(
                            map_id=map_id,
                            instance_id=901 + order,
                            group_id=5,
                            room_order=order,
                            policy_version=1,
                            route_key=f"cask-{map_id}-{order}",
                            evidence_hashes={},
                        ),
                        room_cells=cells,
                    )
                    character = dict(
                        id=7,
                        account_id=2,
                        map_id=map_id,
                        instance_id=901 + order,
                        x=cells[0][0],
                        y=cells[0][1],
                        z=cells[0][2],
                    )
                    reference = room["monsters"][0]["reference"]
                    members = [
                        dict(
                            id=-7,
                            ref=reference,
                            x=cells[-1][0],
                            y=cells[-1][1],
                            z=cells[-1][2],
                        )
                    ]
                    arena = dict(
                        map_id=map_id,
                        instance_id=901 + order,
                        validated_cells=list(cells),
                        native_border_cells=(),
                    )
                    attached = arena_scene(record, arena, character, members)
                    expected = "wakemu." + descriptor["policy_id"]
                    self.assertEqual(attached["native_initial_glyph_policy"], expected)

                    from types import SimpleNamespace

                    fight = SimpleNamespace(
                        actors={7: SimpleNamespace(id=7)},
                        walkable=set(cells),
                        native_effect_areas={},
                        native_border_cells=(),
                    )
                    roles = SimpleNamespace(
                        map_id=map_id,
                        player_team=0,
                        npc_team=1,
                        monster_references=(reference,),
                    )
                    with patch(
                        "wakfu_server.combat_encounter_roles.assigned_roles",
                        return_value=roles,
                    ):
                        constructors = prepare_declared_glyphs(
                            fight, attached, 10000, definitions
                        )
                    self.assertEqual(
                        [row["reference"] for row in constructors],
                        [
                            row["reference"]
                            for row in descriptor["native_initial_glyphs"]
                        ],
                    )
                    self.assertTrue(
                        all(row["policy"] == expected for row in constructors)
                    )

                    if map_id == 720:
                        explicit = dict(arena, native_initial_glyph_policy="")
                        explicit_attached = arena_scene(
                            record, explicit, character, members
                        )
                        self.assertEqual(
                            explicit_attached["native_initial_glyph_policy"], ""
                        )
                        with patch(
                            "wakfu_server.combat_encounter_roles.assigned_roles",
                            return_value=roles,
                        ):
                            with self.assertRaisesRegex(
                                ValueError,
                                "declared native glyph constructor authority",
                            ):
                                prepare_declared_glyphs(
                                    fight, explicit_attached, 10000, definitions
                                )


if __name__ == "__main__":
    unittest.main()
