"""Ordered owned-room mechanics preserve real producers and once-only flags."""

from copy import deepcopy
import json
from datetime import datetime, timezone
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import wakfu_server
from wakfu_server import owned_story_controller as controller

PROFILE = (
    Path(__file__).parents[1]
    / "wakfu_server/maps/owned_story_profiles/astrub-temple-887.json"
)


class OwnedStoryPlanningTests(unittest.TestCase):
    def test_hangar_guidance_precedes_the_first_inspection_stop(self):
        name = "nations-sufokia-hangar-1096"
        story = json.loads(PROFILE.with_name(name + ".json").read_text())
        trial = json.loads(PROFILE.with_name(name + ".trials.json").read_text())[
            "trials"
        ][0]
        steps = {
            step["reference"]: step["id"]
            for step in story["steps"]
            if step["kind"] == "npc_spoken"
        }
        for fare in (9366, 9367):
            self.assertIn(b"again", controller.progression_hint(story, steps[fare])[1])
        self.assertEqual(trial["requires_story_steps"], [steps[9420]])
        message = controller.progression_hint(story, steps[9420])[1]
        for x, y, _ in trial["checkpoints"]:
            _, marker, message = message.partition(f"({x},{y})".encode())
            self.assertTrue(marker)

    def setUp(self):
        self.profile = json.loads(PROFILE.read_text())
        self.configuration = dict(topology=dict(owned_story_controller=self.profile))

    def test_native_position_trigger_requires_declaration_and_committed_cell(self):
        selected = json.loads(PROFILE.with_name("zinit-vessel-1121.json").read_text())
        native = json.loads(
            PROFILE.with_name("zinit-vessel-1121.native.v1.json").read_text()
        )
        character = dict(id=7, account_id=3, instance_id=99, map_id=1121)
        apply_effects = Mock(return_value=[])
        db = Mock()
        store = SimpleNamespace(now=lambda: datetime.now(timezone.utc))
        with (
            patch.object(
                wakfu_server,
                "world_static",
                SimpleNamespace(objects=lambda map_id: native["objects"]),
                create=True,
            ),
            patch.object(
                controller, "_scope", return_value=(selected, {"vessel-loaded"})
            ),
            patch.object(controller.storage, "record_event", return_value=True),
        ):
            for source, position in (
                (28014, (-2, 0, 0)),
                (28043, (-17, -184, 0)),
            ):
                with self.subTest(source=source, position=position):
                    with self.assertRaisesRegex(ValueError, "actual native arrival"):
                        controller.on_zone_trigger(
                            db,
                            store,
                            dict(character, **dict(zip("xyz", position))),
                            source,
                            apply_effects=apply_effects,
                        )
            apply_effects.assert_not_called()
            result = controller.on_zone_trigger(
                db,
                store,
                dict(character, x=-31, y=-61, z=0),
                28014,
                apply_effects=apply_effects,
            )
        self.assertTrue(result["applied"])
        self.assertEqual(result["step"], "screen-arrived")
        self.assertEqual(
            apply_effects.call_args.args[-1],
            [{"kind": "quest_objective", "quest_id": 3244, "objective_id": 7499}],
        )

    def test_optional_gobgob_visit_needs_all_three_camp_examinations(self):
        from wakfu_server.owned_physical_entry import optional_phase_allowed

        camp = json.loads(
            PROFILE.with_name("zinit-wild-camp-cave-1138.json").read_text()
        )
        phase = controller.optional_entry_phase(camp)
        self.assertEqual(phase, (3224, (6742, 6743, 6744)))
        for completed, running in (({6742, 6744}, True), ({6742, 6743, 6744}, False)):
            self.assertFalse(
                optional_phase_allowed(
                    phase,
                    {
                        "IsAchievementRunning": lambda _quest: running,
                        "IsAchievementObjectiveComplete": completed.__contains__,
                    },
                )
            )
        self.assertTrue(
            optional_phase_allowed(
                phase,
                {
                    "IsAchievementRunning": lambda quest: quest == 3224,
                    "IsAchievementObjectiveComplete": {6742, 6743, 6744}.__contains__,
                },
            )
        )

    def test_dungeon_hints_use_real_steps_and_only_publish_on_settlement(self):
        for profile_id, hints in controller._PROGRESSION_HINTS.items():
            sources = list(PROFILE.parent.glob(f"{profile_id}.json"))
            sources.extend(PROFILE.parent.glob(f"{profile_id}.controller.json"))
            sources.extend(PROFILE.parent.glob(f"{profile_id}.v[0-9]*.json"))
            sources.extend(PROFILE.parent.glob(f"{profile_id}.amulet.v[0-9]*.json"))
            steps = set()
            for source in sources:
                selected = json.loads(source.read_text())
                if selected.get("schema") == controller.SCHEMA:
                    steps.update(step["id"] for step in selected["steps"])
            with self.subTest(profile=profile_id):
                self.assertLessEqual(hints.keys(), steps)

        completed = {"room1-victory"}
        kwargs = dict(
            kind="interactive",
            reference=23399,
            evidence={},
            apply_effects=Mock(return_value=[]),
        )
        owner = {"id": 1, "instance_id": 2}
        store = SimpleNamespace(now=lambda: datetime.now(timezone.utc))
        with patch.object(controller.storage, "record_event", return_value=True):
            result = controller._settle(
                None, store, owner, self.profile, completed, **kwargs
            )
            replay = controller._settle(
                None, store, owner, self.profile, completed | {result["step"]}, **kwargs
            )
        [(opcode, body)] = result["packets"]
        self.assertEqual(opcode, 349)
        self.assertIn(b"opens automatically", body[4:])
        self.assertEqual(replay["packets"], [])

    def test_physical_entry_is_independent_of_quests_but_story_admission_is_not(self):
        from wakfu_server import companions, dungeon_instances, dungeon_runtime_config
        from wakfu_server import owned_companion_rescue
        from wakfu_server.achievements import owned_quest_encounters

        cases = (
            ("questless", [], [], False, False),
            ("active-main", [2166], [], False, True),
            ("stale-running-and-completed", [2166], [2166], False, False),
            ("completed-main-only", [], [2166], False, False),
            ("followup-running", [2170], [2166], True, False),
            ("followup-completed", [], [2166, 2170], True, False),
        )
        for name, running, completed, expects_admission, expects_advance in cases:
            with self.subTest(case=name):
                character = dict(id=7, account_id=3, map_id=887, instance_id=99)
                db = Mock()
                db.execute.return_value.fetchone.return_value = dict(id=7, account_id=3)
                store = SimpleNamespace(character=Mock(return_value=character))
                session = dict(instance_id=99, context_policy_version=1, members=[7])
                state = dict(completed=completed, running=running)
                arrival_packets = [(13832, b"earned-arrival")]
                advance = Mock(return_value=arrival_packets)
                admit = Mock(return_value=[])
                with (
                    patch.object(
                        dungeon_instances, "canonical_context_key", return_value="route"
                    ),
                    patch.object(
                        dungeon_runtime_config, "pinned_configuration", return_value={}
                    ),
                    patch.object(companions, "controlled_count", return_value=0),
                    patch.object(controller, "policy", return_value=self.profile),
                    patch.object(
                        controller, "_scope", return_value=(self.profile, set())
                    ),
                    patch.object(controller.storage, "load_locked", return_value=state),
                    patch.object(owned_quest_encounters, "_advance", advance),
                    patch.object(owned_companion_rescue, "admit", admit),
                ):
                    controller.initialize(db, session, dict(route="route"), store=store)
                if expects_advance:
                    advance.assert_called_once()
                    self.assertEqual(advance.call_args.args[4], 4288)
                    self.assertEqual(session["entry_mission_packets"], arrival_packets)
                else:
                    advance.assert_not_called()
                    self.assertNotIn("entry_mission_packets", session)
                if expects_admission:
                    admit.assert_called_once()
                else:
                    admit.assert_not_called()
                self.assertEqual(
                    session["owned_story_controller"],
                    dict(owner=7, policy=self.profile["id"]),
                )

    def test_cave_world_ready_records_the_exact_native_instance_entrance(self):
        from wakfu_server import dungeon_runtime_config, owned_story_mechanics

        config_path = (
            Path(__file__).parents[1]
            / "wakfu_server/maps/owned_story_profiles/zinit-cult-cave-987.configuration.json"
        )
        configuration = json.loads(config_path.read_text())
        selected = configuration["topology"]["owned_story_controller"]
        route = configuration["route"]
        admitted = dict(
            context_route_key=route["key"],
            context_policy_version=configuration["version"],
            entry_map_id=route["entry_map_id"],
            entry_object_id=route["entry_object_id"],
            entry_destination_id=route["destination_id"],
        )
        character = dict(id=369, account_id=12, map_id=987, instance_id=919)
        store = object()

        def invoke(entry):
            db = Mock()
            db.execute.return_value.fetchone.return_value = entry
            settle = Mock(return_value={"applied": True, "packets": []})
            with (
                patch.object(controller, "_scope", return_value=(selected, set())),
                patch.object(
                    dungeon_runtime_config,
                    "pinned_configuration",
                    return_value=configuration,
                ),
                patch.object(owned_story_mechanics, "executor", return_value=Mock()),
                patch.object(controller, "_settle", settle),
            ):
                result = controller.on_world_ready(db, store, character)
            return result, settle

        result, settle = invoke(admitted)
        self.assertEqual(result, {"applied": True, "packets": []})
        evidence = settle.call_args.kwargs["evidence"]
        self.assertEqual(
            (
                evidence["route_key"],
                evidence["entry_map_id"],
                evidence["source_id"],
                evidence["destination_id"],
            ),
            ("quest-map-987-25392-2233", 986, 25392, 2233),
        )

        db = Mock()
        db.execute.return_value.fetchone.return_value = dict(
            admitted, entry_object_id=25393
        )
        with (
            patch.object(controller, "_scope", return_value=(selected, set())),
            patch.object(
                dungeon_runtime_config,
                "pinned_configuration",
                return_value=configuration,
            ),
            patch.object(owned_story_mechanics, "executor", return_value=Mock()),
            patch.object(controller, "_settle") as rejected_settle,
        ):
            with self.assertRaisesRegex(ValueError, "exact native entrance"):
                controller.on_world_ready(db, store, character)
        rejected_settle.assert_not_called()

    def test_null_admission_objective_is_valid_and_never_fakes_quest_5305(self):
        from wakfu_server import companions, dungeon_instances, dungeon_runtime_config
        from wakfu_server import owned_companion_rescue
        from wakfu_server.achievements import owned_quest_encounters

        profile = deepcopy(self.profile)
        profile["admission"] = dict(
            quest_id=5305, objective_id=None, continuation_quest_id=5306
        )
        configuration = dict(topology=dict(owned_story_controller=profile))
        self.assertIs(controller.policy(configuration), profile)
        character = dict(id=7, account_id=3, map_id=887, instance_id=99)
        db = Mock()
        db.execute.return_value.fetchone.return_value = dict(id=7, account_id=3)
        store = SimpleNamespace(character=Mock(return_value=character))
        session = dict(instance_id=99, context_policy_version=1, members=[7])
        state = dict(running=[5305], completed=[], objectives=[])
        advance = Mock()
        with (
            patch.object(
                dungeon_instances, "canonical_context_key", return_value="route"
            ),
            patch.object(
                dungeon_runtime_config,
                "pinned_configuration",
                return_value=configuration,
            ),
            patch.object(companions, "controlled_count", return_value=0),
            patch.object(controller, "_scope", return_value=(profile, set())),
            patch.object(controller.storage, "load_locked", return_value=state),
            patch.object(owned_quest_encounters, "_advance", advance),
            patch.object(owned_companion_rescue, "admit") as admit,
        ):
            controller.initialize(db, session, dict(route="route"), store=store)

        advance.assert_not_called()
        admit.assert_not_called()
        self.assertEqual(state["running"], [5305])
        self.assertEqual(state["completed"], [])
        self.assertEqual(state["objectives"], [])
        self.assertEqual(
            session["owned_story_controller"], dict(owner=7, policy=profile["id"])
        )

    def test_room_admission_accepts_native_room_actor_roles_and_rejects_malformed_roles(
        self,
    ):
        valid = deepcopy(self.profile)
        valid["steps"][0]["kind"] = "room_admission"
        valid["steps"][0]["effects"][0]["arguments"] = ["room_actor:1:0"]
        selected = controller.policy(dict(topology=dict(owned_story_controller=valid)))
        self.assertIs(selected, valid)
        self.assertEqual(
            controller.plan(valid, set(), kind="room_admission", reference=887),
            valid["steps"][0],
        )

        for value in (
            "room_actor:0:0",
            "room_actor:1:-1",
            "room_actor:01:0",
            "room_actor:1:00",
            "room_actor:1",
            "room_actor:-2:0",
        ):
            malformed = deepcopy(valid)
            malformed["steps"][0]["effects"][0]["arguments"] = [value]
            with (
                self.subTest(actor_role=value),
                self.assertRaisesRegex(ValueError, "native identity"),
            ):
                controller.policy(dict(topology=dict(owned_story_controller=malformed)))

    def test_admission_quest_and_continuation_ids_stay_positive_when_objective_is_null(
        self,
    ):
        baseline = deepcopy(self.profile)
        baseline["admission"]["objective_id"] = None
        self.assertIs(
            controller.policy(dict(topology=dict(owned_story_controller=baseline))),
            baseline,
        )
        for field in ("quest_id", "continuation_quest_id"):
            for invalid in (0, -1, True):
                malformed = deepcopy(baseline)
                malformed["admission"][field] = invalid
                with (
                    self.subTest(field=field, value=invalid),
                    self.assertRaisesRegex(ValueError, "admission"),
                ):
                    controller.policy(
                        dict(topology=dict(owned_story_controller=malformed))
                    )
        for invalid in (0, -1, True):
            malformed = deepcopy(baseline)
            malformed["admission"]["objective_id"] = invalid
            with (
                self.subTest(field="objective_id", value=invalid),
                self.assertRaisesRegex(ValueError, "admission"),
            ):
                controller.policy(dict(topology=dict(owned_story_controller=malformed)))

    def test_native_five_room_flow_uses_four_real_encounters_and_an_actual_puzzle(self):
        selected = controller.policy(self.configuration)
        self.assertIs(selected, self.profile)
        fights = [row for row in selected["steps"] if row["kind"] == "room_victory"]
        self.assertEqual([row["reference"] for row in fights], [1, 2, 3, 4])
        self.assertEqual(
            [row["id"] for row in fights],
            ["room1-victory", "room2-victory", "room4-victory", "boss-victory"],
        )
        self.assertTrue(
            any(row["id"] == "puzzle-second-lever" for row in selected["steps"])
        )
        artifact = next(
            row for row in selected["steps"] if row["id"] == "artifact-chest"
        )
        self.assertIn(dict(kind="native_loot", table_id=2437), artifact["effects"])

    def test_callbacks_chests_and_room_wins_cannot_skip_the_actual_order(self):
        for kind, reference in (
            ("interactive", 23399),
            ("room_victory", 4),
            ("scenario_complete", 2),
            ("interactive", 23583),
        ):
            self.assertIsNone(
                controller.plan(self.profile, set(), kind=kind, reference=reference)
            )
        state = set()
        for step in self.profile["steps"]:
            planned = controller.plan(
                self.profile, state, kind=step["kind"], reference=step["reference"]
            )
            self.assertEqual(planned, step)
            state.add(planned["id"])
            # Shared native callback2 is accepted only at its particular stage;
            # after completion it cannot replay that stage's effects.
            replay = controller.plan(
                self.profile, state, kind=step["kind"], reference=step["reference"]
            )
            self.assertNotEqual(replay, step)
        self.assertEqual(len(state), 17)

    def test_reconnect_projects_flags_without_replaying_loot_or_cinematics(self):
        done = {row["id"] for row in self.profile["steps"]}
        effects = controller.presentation_state(self.profile, done)
        self.assertTrue(effects)
        self.assertEqual({effect["kind"] for effect in effects}, {"element_state"})
        by_id = {effect["object_id"]: effect for effect in effects}
        self.assertFalse(by_id[23399]["usable"])
        self.assertEqual(by_id[23399]["state"], 3)
        self.assertEqual(by_id[23424]["state"], 0)
        self.assertFalse(by_id[23424]["blocks_movement"])

    def test_a_key_enables_the_native_gate_action_but_does_not_open_its_collision(self):
        steps = {"room1-victory", "room1-key"}
        enabled = {
            row["object_id"]: row
            for row in controller.presentation_state(self.profile, steps)
        }[23400]
        self.assertTrue(enabled["usable"])
        self.assertTrue(enabled["blocks_movement"])
        self.assertEqual(enabled["state"], 1)
        opened = {
            row["object_id"]: row
            for row in controller.presentation_state(
                self.profile, steps | {"room1-gate"}
            )
        }[23400]
        self.assertFalse(opened["blocks_movement"])
        self.assertEqual(opened["state"], 2)

    def test_foreign_receipts_forward_edges_and_duplicate_steps_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "another profile"):
            controller.plan(self.profile, {"foreign"}, kind="room_victory", reference=1)
        for mutation in ("forward", "duplicate", "visual_only"):
            malformed = deepcopy(self.configuration)
            steps = malformed["topology"]["owned_story_controller"]["steps"]
            if mutation == "forward":
                steps[0]["requires"] = ["boss-victory"]
            elif mutation == "duplicate":
                steps.append(deepcopy(steps[0]))
            else:
                effect = next(
                    effect
                    for step in steps
                    for effect in step["effects"]
                    if effect["kind"] == "element_state"
                )
                del effect["blocks_movement"]
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                controller.policy(malformed)

    def test_unavailable_effect_adapter_cannot_create_a_completion_receipt(self):
        record = Mock()
        with patch.object(controller.storage, "record_event", record):
            with self.assertRaisesRegex(ValueError, "native mechanic"):
                controller._settle(
                    None,
                    None,
                    dict(id=1, instance_id=22),
                    self.profile,
                    set(),
                    kind="room_victory",
                    reference=1,
                    evidence={},
                    apply_effects=None,
                )
        record.assert_not_called()

    def test_failed_native_mechanic_cannot_record_its_step(self):
        record = Mock()
        apply = Mock(side_effect=ValueError("native key payment rejected"))
        with patch.object(controller.storage, "record_event", record):
            with self.assertRaisesRegex(ValueError, "key payment"):
                controller._settle(
                    None,
                    None,
                    dict(id=1, instance_id=22),
                    self.profile,
                    set(),
                    kind="room_victory",
                    reference=1,
                    evidence={},
                    apply_effects=apply,
                )
        record.assert_not_called()

    def test_cinematic_callback_requires_owned_pending_marker_and_offered_scene_receipt(
        self,
    ):
        character = dict(id=1, instance_id=22)
        artifact_index = next(
            i
            for i, row in enumerate(self.profile["steps"])
            if row["id"] == "artifact-chest"
        )
        done = {row["id"] for row in self.profile["steps"][: artifact_index + 1]}
        with patch.object(controller, "_scope", return_value=(self.profile, done)):
            for marker in (None, (23, "artifact-scene-done"), (22, "boss-intro-done")):
                with (
                    self.subTest(marker=marker),
                    self.assertRaisesRegex(ValueError, "not pending"),
                ):
                    controller.on_scene_complete(
                        None,
                        None,
                        character,
                        struct.pack(">i", 2),
                        pending_step=marker,
                        apply_effects=Mock(),
                    )
            apply = Mock(return_value=[(12344, b"native")])
            with patch.object(controller.storage, "record_event", return_value=True):
                result = controller.on_scene_complete(
                    None,
                    SimpleNamespace(now=lambda: datetime.now(timezone.utc)),
                    character,
                    struct.pack(">i", 2),
                    pending_step=(22, "artifact-scene-done"),
                    apply_effects=apply,
                )
        self.assertTrue(result["applied"])
        self.assertEqual(result["step"], "artifact-scene-done")

    def test_vessel_ullu_deadline_commits_the_native_landing_and_resets_movement(self):
        from wakfu_server import dungeon_runtime, owned_story_mechanics
        from wakfu_server.application import owned_story_dispatch

        config = json.loads(
            PROFILE.with_name("zinit-vessel-1121.configuration.v2.json").read_text()
        )
        story = config["topology"]["owned_story_controller"]
        done = {"present-cryo-crossed", "present-ullu-scene-offered"}
        owner = dict(
            id=7, account_id=3, map_id=1121, instance_id=99, x=-10, y=-234, z=0
        )
        db, store, session = Mock(), Mock(), Mock()
        state, runtime = session.state, session.runtime
        state.character = dict(owner)
        state.account_id, state.generation = 3, "lease"
        db.execute.return_value.fetchone.return_value = {
            "payload": {"created_ms": 1000}
        }
        db.execute.return_value.rowcount = 1
        apply = Mock(return_value=[(13832, b"objective")])
        with (
            patch.object(controller, "_scope", return_value=(story, done)),
            patch.object(
                controller.storage, "record_event", return_value=True
            ) as receipt,
            patch.object(owned_story_mechanics, "executor", return_value=apply),
            patch.object(
                dungeon_runtime,
                "configuration_for_instance",
                return_value=(None, config),
            ),
        ):
            store.now.return_value.timestamp.return_value = 70.9
            self.assertFalse(controller.complete_due_scene(db, store, owner)["applied"])
            self.assertEqual(owner, state.character)
            receipt.assert_not_called()
            store.now.return_value.timestamp.return_value = 71
            outcome = controller.complete_due_scene(db, store, owner)
            self.assertEqual(outcome["step"], "present-ullu-scene-seen")
            self.assertEqual(
                apply.call_args.args[-1],
                [dict(kind="quest_objective", quest_id=3609, objective_id=7403)],
            )
            self.assertEqual(
                db.execute.call_args.args[1],
                (-11, -231, 0, 7, 3, 1121, 99, -10, -234, 0),
            )
            self.assertEqual(
                outcome["packets"][-1],
                (13530, struct.pack(">qiihBi", 7, -11, -231, 0, 3, -1)),
            )
            done.add(outcome["step"])
            self.assertFalse(controller.complete_due_scene(db, store, owner)["applied"])
            receipt.assert_called_once()
        with patch.object(owned_story_dispatch, "refresh_group"):
            owned_story_dispatch.publish(session, dict(outcome, character=owner))
        self.assertEqual(state.position, dict(x=-11, y=-231, z=0))
        runtime.Movement.assert_called_once_with(state.position)
        runtime.POSITIONS.rebind_selected.assert_called_once_with(3, "lease", 7)
        session.mark_static_sync_pending.assert_called_once()

    def test_reviewed_private_controls_keep_native_solidity_and_authored_gates(self):
        from wakfu_server import world_static

        def payload(packets, identity):
            return next(
                body[10:]
                for opcode, body in packets
                if opcode == 12344 and struct.unpack_from(">q", body)[0] == identity
            )

        for name, source, unlock, action, visible in (
            (
                "enurado-voyager-chest-855",
                22553,
                "chest-arrived",
                "third-lower-panel",
                True,
            ),
            (
                "enurado-embassy-864",
                22458,
                "reserve-preparation",
                "bottle-confirmed",
                False,
            ),
            ("sacrifices-summit-1304", 32884, "voyager-defeated", "time-stopped", True),
        ):
            with self.subTest(name=name):
                selected = json.loads(PROFILE.with_name(name + ".json").read_text())
                native = world_static.dynamic_state(selected["map_id"], source)
                locked = native[:9] + bytes((visible, False)) + native[11:]
                available = native[:9] + bytes((True, True)) + native[11:]
                completed = {unlock}
                self.assertEqual(
                    payload(controller.element_packets(selected, set()), source), locked
                )
                self.assertEqual(
                    payload(controller.element_packets(selected, completed), source),
                    available,
                )
                self.assertEqual(
                    payload(
                        controller.element_packets(selected, completed | {action}),
                        source,
                    ),
                    locked,
                )
                grilles = (
                    {23198, 23199, 23200, 23027, 23028, 23029}
                    if source == 22553
                    else set()
                )
                self.assertEqual(
                    set(controller._additional_element_states(selected, completed)),
                    grilles | {source},
                )
                with patch.object(
                    world_static, "dynamic_state", return_value=available
                ):
                    self.assertEqual(
                        set(controller._additional_element_states(selected, completed)),
                        grilles,
                    )
                # A future explicit state owns the control even before its step runs.
                selected["steps"][-1]["effects"].append(
                    dict(
                        kind="element_state",
                        object_id=source,
                        state=1,
                        visible=True,
                        usable=False,
                        blocks_movement=True,
                    )
                )
                self.assertEqual(
                    set(controller._additional_element_states(selected, completed)),
                    grilles,
                )

    def test_private_lab_restores_only_the_three_controls_and_unlocks_c_last(self):
        selected = json.loads(
            PROFILE.with_name("nations-brakmar-platforms-1082.json").read_text()
        )
        owner = dict(id=7, account_id=3, instance_id=99, map_id=1082)
        store = SimpleNamespace(now=lambda: datetime.now(timezone.utc))
        db = Mock()
        positions = {26858: (7, -6, -4), 26915: (17, -6, -4), 26914: (16, -4, -4)}

        def controls(packets):
            result = {}
            for opcode, body in packets:
                if opcode != 12344:
                    continue
                source = struct.unpack_from(">q", body)[0]
                state, visible, usable, _, solid, blocking = struct.unpack_from(
                    ">h6Bi", body, 17
                )[:6]
                self.assertEqual((state, visible, solid, blocking), (1, 1, 1, 1))
                result[source] = usable
            return result

        def operate(source):
            actor = dict(owner, **dict(zip("xyz", positions[source])))
            result = controller.interact(
                db, store, actor, struct.pack(">qHH", source, 0, 0), apply_effects=apply
            )
            if result["applied"]:
                completed.add(result["step"])
            return controls(result["packets"])

        for first, second in ((26858, 26915), (26915, 26858)):
            completed = set()
            apply = Mock(return_value=[])
            with (
                self.subTest(first=first),
                patch.object(controller, "_scope", return_value=(selected, completed)),
                patch.object(controller.storage, "record_event", return_value=True),
            ):
                self.assertEqual(
                    controls(controller.element_packets(selected, completed)),
                    {first: 0, second: 0, 26914: 0},
                )
                ready = controller._settle(
                    db,
                    store,
                    owner,
                    selected,
                    completed,
                    kind="world_ready",
                    reference=1082,
                    evidence={},
                    apply_effects=lambda *_: [],
                )
                self.assertEqual(controls(ready["packets"]), {first: 1, second: 1})
                completed.add(ready["step"])
                self.assertEqual(operate(26914), {})
                apply.assert_not_called()
                self.assertEqual(operate(first), {first: 0})
                self.assertEqual(operate(first), {})
                self.assertEqual(operate(26914), {})
                self.assertEqual(
                    controls(controller.element_packets(selected, completed)),
                    {first: 0, second: 1, 26914: 0},
                )
                self.assertEqual(operate(second), {second: 0, 26914: 1})
                self.assertEqual(operate(26914), {26914: 0})
                self.assertEqual(apply.call_count, 3)
                self.assertEqual(
                    controls(controller.element_packets(selected, completed)),
                    {first: 0, second: 0, 26914: 0},
                )

    def test_tomb_timed_action_accepts_only_its_native_diagonal_on_a_connected_floor(
        self,
    ):
        from wakfu_server import (
            dungeon_runtime,
            owned_story_object_operations as operations,
        )

        configuration = json.loads(
            PROFILE.with_name("old-bonta-cemetery-1034.configuration.json").read_text()
        )
        selected = configuration["topology"]["owned_story_controller"]
        completed = {"cemetery-ready"}
        character = dict(
            id=7, account_id=3, instance_id=99, map_id=1034, x=27, y=-20, z=-20
        )
        body = struct.pack(">qHH", 26238, 0, 0)
        db = Mock()
        store = SimpleNamespace(now=lambda: datetime.now(timezone.utc))
        with (
            patch.object(controller, "_scope", return_value=(selected, completed)),
            patch.object(
                dungeon_runtime,
                "configuration_for_instance",
                return_value=({}, configuration),
            ),
            patch.object(operations.mechanics, "allowed", return_value=True),
            patch.object(controller.storage, "record_event", return_value=True),
        ):
            # The original eye action walks from the cardinal cell to the QV diagonal.
            for actor in (dict(character, x=26, y=-18), character):
                choice = operations.selection(db, store, actor, body)
                self.assertEqual(choice["duration_ms"], 2000)
                self.assertEqual(choice["step"], "grave-examined")
            for actor in (
                dict(character, y=-18),
                dict(character, z=-19),
                dict(character, x=28),
            ):
                with (
                    self.subTest(actor=actor),
                    self.assertRaisesRegex(ValueError, "range"),
                ):
                    operations.selection(db, store, actor, body)
            with (
                patch.object(
                    controller,
                    "collision_projection",
                    return_value=dict(blocked={(27, -19, -20)}),
                ),
                self.assertRaisesRegex(ValueError, "range"),
            ):
                operations.selection(db, store, character, body)
            result = controller.interact(
                db, store, character, body, apply_effects=Mock(return_value=[])
            )
            self.assertEqual(result["step"], "grave-examined")
            completed.add(result["step"])
            self.assertIsNone(operations.selection(db, store, character, body))

    def test_viewless_passages_require_a_stop_at_the_unlocked_entrance(self):
        from wakfu_server import owned_story_mechanics as mechanics

        store = SimpleNamespace(now=lambda: datetime.now(timezone.utc))
        for profile, route in (
            (
                "nations-mechamummy-palace-1084",
                (
                    (26829, (5, -27, -22), (6, -27, -23)),
                    (26830, (29, -31, -43), (29, -32, -43)),
                    (26831, (29, -61, -65), (29, -62, -65)),
                ),
            ),
            (
                "nations-sufokia-temple-1095",
                (
                    (27265, (-20, 0, 0), (-21, 0, 0)),
                    (27274, (-45, 0, 0), (-46, 0, 0)),
                ),
            ),
        ):
            selected = json.loads(PROFILE.with_name(profile + ".json").read_text())
            objects = {r["id"]: r for r in mechanics.sources(selected)["objects"]}
            completed = set()
            actor = dict(id=7, account_id=3, instance_id=99, map_id=selected["map_id"])

            def arrive(position, path):
                return controller.on_passage_arrival(
                    None,
                    store,
                    dict(actor, **dict(zip("xyz", position))),
                    selected,
                    completed,
                    path,
                )

            with (
                self.subTest(profile=profile),
                patch.object(controller, "_scope", return_value=(selected, completed)),
                patch.object(
                    controller.storage, "record_event", return_value=True
                ) as record,
                patch.object(
                    controller.storage,
                    "load_locked",
                    return_value={
                        "running": {2930},
                        "completed": set(),
                    },
                ),
                patch(
                    "wakfu_server.achievements.owned_quest_encounters._advance",
                    return_value=[],
                ) as advance,
            ):
                _, previous, locked = route[1]
                self.assertIsNone(arrive(locked, (previous, locked)))
                for object_id, previous, position in route:
                    door = tuple(objects[object_id][k] for k in "xyz")
                    path = (previous, position)
                    wrong_floor = (*position[:2], position[2] + 1)
                    self.assertIsNone(arrive(wrong_floor, (previous, wrong_floor)))
                    self.assertIsNone(arrive(position, path[::-1]))
                    self.assertIsNone(arrive(position, (position, position)))
                    self.assertIsNone(arrive(previous, (*path, previous)))
                    self.assertIn(
                        door,
                        controller.collision_projection(selected, completed)["blocked"],
                    )
                    result = arrive(position, path)
                    self.assertTrue(result["applied"])
                    self.assertEqual(
                        record.call_args.args[-1]["evidence"],
                        dict(
                            action=17,
                            object_id=object_id,
                            parameter=0,
                            approach=list(position),
                        ),
                    )
                    self.assertIn(
                        (12344, object_id),
                        [
                            (opcode, struct.unpack_from(">q", payload)[0])
                            for opcode, payload in result["packets"]
                            if opcode == 12344
                        ],
                    )
                    completed.add(result["step"])
                    self.assertIn(
                        door,
                        controller.collision_projection(selected, completed)["opened"],
                    )
                    self.assertIsNone(arrive(position, path))
                    self.assertFalse(
                        controller.interact(
                            None,
                            store,
                            dict(actor, **dict(zip("xyz", position))),
                            struct.pack(">qHH", object_id, 17, 0),
                            apply_effects=mechanics.executor(selected),
                        )["applied"]
                    )
                self.assertEqual(record.call_count, len(route))
                if selected["map_id"] == 1095:
                    advance.assert_called_once()
                    self.assertEqual(advance.call_args.args[4], 6311)
                else:
                    advance.assert_not_called()

    def test_native_private_interaction_uses_exact_object_and_position(self):
        native = dict(
            id=23399, type="GenericActivableInteractiveElement", x=-4, y=-8, z=0
        )
        world = SimpleNamespace(objects=Mock(return_value=[native]))
        character = dict(id=1, instance_id=22, map_id=887, x=-4, y=-7, z=0)
        with (
            patch.object(wakfu_server, "world_static", world, create=True),
            patch.object(
                controller, "_scope", return_value=(self.profile, {"room1-victory"})
            ),
            patch.object(controller.storage, "record_event", return_value=True),
        ):
            result = controller.interact(
                None,
                SimpleNamespace(now=lambda: datetime.now(timezone.utc)),
                character,
                struct.pack(">qHH", 23399, 0, 0),
                apply_effects=Mock(return_value=[]),
            )
            self.assertTrue(result["applied"])
            for body in (
                b"",
                struct.pack(">qHH", 23399, 1, 0),
                struct.pack(">qHH", 999, 0, 0),
            ):
                with self.subTest(body=body), self.assertRaises(ValueError):
                    controller.interact(
                        None, None, character, body, apply_effects=Mock()
                    )
            with self.assertRaisesRegex(ValueError, "range"):
                controller.interact(
                    None,
                    None,
                    dict(character, z=12),
                    struct.pack(">qHH", 23399, 0, 0),
                    apply_effects=Mock(),
                )


if __name__ == "__main__":
    unittest.main()
