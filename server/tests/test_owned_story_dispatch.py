"""Dispatcher hooks keep optional companion rescue separate from room receipts."""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import owned_companion_rescue
from wakfu_server.application import owned_story_dispatch
from wakfu_server import owned_story_controller
from wakfu_server import owned_story_mechanics

PROFILE = (
    Path(__file__).parents[1]
    / "wakfu_server/maps/owned_story_profiles/astrub-temple-887.json"
)


class OwnedStoryDispatchTests(unittest.TestCase):
    def test_clinic_loader_retries_keep_patient_menus_until_scene_or_chunk_reload(self):
        from wakfu_server import owned_story_traps, world_static
        from wakfu_server.application import owned_object_trial_dispatch
        from wakfu_server.interactive_publication import InteractivePublication

        selected = json.loads((PROFILE.parent / "frigost-past-534.json").read_text())
        character = dict(id=7, map_id=534, instance_id=(1 << 57) + 22, x=-7, y=-1, z=0)
        completed = set()
        store = SimpleNamespace(
            connection=lambda: nullcontext(None), character=lambda *_: character
        )
        runtime = SimpleNamespace(STORE=store, send_batch=Mock())
        state = SimpleNamespace(
            character=character,
            account_id=3,
            generation="lease",
            service="world",
            connection=SimpleNamespace(
                interactive_publication=InteractivePublication(world_static.objects)
            ),
        )
        session = SimpleNamespace(runtime=runtime, state=state)

        def load(x, y, *, rebuild=False, chunks=None):
            publication = state.connection.interactive_publication
            frames = struct.pack(">IH", 6, 13974) if rebuild else b""
            frames += struct.pack(">IHii", 14, 12318, x, y)
            publication.transform(frames, character)
            owned_story_dispatch.hydrate(
                session, chunks=publication.visible if chunks is None else chunks
            )
            return [
                struct.unpack_from(">q", body, 3)[0]
                for opcode, body in runtime.send_batch.call_args.args[2]
                if opcode == 12608
            ]

        with (
            patch.object(owned_object_trial_dispatch, "hydrate"),
            patch.object(owned_story_dispatch, "stage_ready", return_value=False),
            patch.object(owned_story_dispatch, "_configuration", return_value={}),
            patch.object(
                owned_story_controller, "_scope", return_value=(selected, completed)
            ),
            patch.object(
                owned_story_traps, "projection", return_value={"active": False}
            ),
        ):
            self.assertEqual(load(-7, 0, rebuild=True), [])
            completed.add("past-clinic-entered")
            patients = load(-7, 0)
            self.assertEqual(len(set(patients)), 10)
            for x in (-7, -7, -5, -5):
                self.assertEqual(load(x, -1), [])
            completed.add("patient-2420-treated")
            self.assertEqual(load(-5, -1, chunks={(-1, -1)}), [])
            self.assertEqual(load(-5, -1), [])
            self.assertEqual(load(54, 0), [])
            upper = load(-7, 0, chunks={(-1, -1)})
            self.assertEqual(upper, patients[:4])
            self.assertEqual(load(-7, 0), patients[4:])
            self.assertEqual(load(-7, 0, rebuild=True), patients)
            state.connection = SimpleNamespace(
                interactive_publication=InteractivePublication(world_static.objects)
            )
            runtime.send_batch.side_effect = OSError("retry")
            with self.assertRaises(OSError):
                load(-7, 0)
            runtime.send_batch.side_effect = None
            self.assertEqual(load(-7, 0), patients)

    def test_drill_exit_cinematic_waits_for_same_owner_full_hydration(self):
        self.assert_return_scene(
            "zinit-cult-cave-987",
            "cave-boss-victory",
            "cave-exit-scene-done",
            victory_event=16023,
            scene_event=16024,
            arguments=(0,),
        )

    def test_public_despair_victory_waits_for_the_matching_loaded_map_once(self):
        from wakfu_server.application import owned_object_trial_dispatch
        from wakfu_server.application.session_world import WorldSessionMixin

        # The two captured 13411 bodies from map 1351, fight 3779.
        intro = bytes.fromhex("0000005494000009b900")
        outro = bytes.fromhex("0000005496000009b900")
        owner = dict(id=1830, map_id=1351, instance_id=0)
        session = WorldSessionMixin()
        state = session.state = SimpleNamespace(
            character=owner,
            generation="lease",
            connection=SimpleNamespace(),
            service="world",
            world_snapshot_pending=True,
            world_snapshot_identity=(1830, "lease", 1351, 0),
            combat_session=None,
            fight=None,
            loaded=True,
        )
        runtime = session.runtime = SimpleNamespace(send_batch=Mock(), record=Mock())
        hold = owned_story_dispatch.defer_return_scene
        hydrate = owned_story_dispatch.hydrate
        session.send_loaded_world_snapshot = lambda **kw: hydrate(session)
        with (
            patch.object(owned_object_trial_dispatch, "hydrate"),
            patch.object(owned_story_dispatch, "stage_ready", return_value=False),
        ):
            self.assertFalse(hold(state, intro))
            self.assertFalse(hold(state, outro[:-1]))
            with patch.dict(owner, instance_id=123):
                self.assertFalse(hold(state, outro))
            with patch.dict(owner, map_id=1350):
                self.assertFalse(hold(state, outro))
            for changed in (dict(id=1831), dict(map_id=1350)):
                self.assertTrue(hold(state, outro))
                with patch.dict(owner, changed):
                    hydrate(session)
                hydrate(session)
            self.assertTrue(hold(state, outro))
            with patch.object(state, "generation", "replacement"):
                hydrate(session)
            hydrate(session)
            self.assertTrue(hold(state, outro))
            hydrate(session, chunks={(0, -1)})
            hydrate(session, room_handoff=True)
            runtime.send_batch.assert_not_called()
            self.assertTrue(session.sync_loaded_world_snapshot(force=True))
            self.assertFalse(session.sync_loaded_world_snapshot(force=True))
            hydrate(session)
            runtime.send_batch.assert_called_once_with(
                state.connection, "world", ((13411, outro),)
            )
            self.assertIsNone(state.connection.owned_story_return_scene)
            self.assertFalse(state.connection.owned_story_active)

    def test_riktus_guards_wait_for_loaded_scene_and_allow_callback_grace(self):
        self.assert_return_scene(
            "amakna-riktus-1158",
            "box-victory",
            "return-prison",
            victory_event=19838,
            scene_event=19837,
        )

    def test_peak_melody_waits_for_full_return_before_its_deadline(self):
        self.assert_return_scene(
            "eliocalypse-aguabrial-peak-1303",
            "dragon-defeated",
            "melody-finished",
            victory_event=21390,
            scene_event=21267,
        )

    def test_horizon_snapshots_keep_retries_but_hide_the_defeated_story_voyager(self):
        from wakfu_server import owned_story_attack_menu
        from wakfu_server.application.world_publication import available_group_packets

        iid, gid, actor = 144115188075857107, 288230376152125440, -1125900155273984
        owner = dict(id=1847, map_id=1295, instance_id=iid)
        voyager = dict(id=actor, ref=5252, map_id=1295, instance_id=iid)
        group = dict(key=(1295, iid, gid), members=[voyager])
        other = dict(key=(1295, iid, gid + 1), members=[dict(voyager, id=actor - 1)])
        payload = dict(
            schema="owned-story-controller-v1",
            step="horizon-defeat",
            instance_id=iid,
            owner=1847,
            evidence=dict(fight_id=3699, original_actor_ids=[actor]),
        )
        db = Mock()
        state = {}

        def select(sql, args):
            self.assertIn("s.room_order=1", sql)
            self.assertIn("quest-npc-1295-3405-654-5127-12282", sql)
            return SimpleNamespace(fetchone=lambda: state.get(args))

        db.execute.side_effect = select
        runtime = SimpleNamespace(
            STORE=SimpleNamespace(connection=lambda: nullcontext(db))
        )
        peer = SimpleNamespace()

        def snapshot():
            return list(available_group_packets(runtime, peer, owner, [group, other]))

        with patch.object(
            owned_story_attack_menu,
            "group_packets",
            side_effect=lambda runtime, members, group_id: [(12608, members[0]["id"])],
        ):
            original = [(12608, actor), (12608, actor - 1)]
            self.assertEqual(
                snapshot(), original
            )  # Initial visit or unqualified abort.
            state[
                iid, 1847, f"owned-story:eliocalypse-4827-horizon:{iid}:horizon-defeat"
            ] = dict(group_id=gid, payload=payload)
            for _ in range(2):  # Both the immediate join and the loaded scene snapshot.
                self.assertEqual(snapshot(), original[1:])
            with patch.dict(payload, evidence=dict(original_actor_ids=[actor - 1])):
                self.assertEqual(snapshot(), original)
            with patch.dict(owner, id=1848):
                self.assertEqual(snapshot(), original)
            with patch.dict(owner, instance_id=0):
                db.reset_mock()
                self.assertEqual(snapshot(), original)
                db.execute.assert_not_called()
            self.assertEqual(group["members"], [voyager])

    def test_horizon_defeat_waits_for_the_loaded_map_and_its_own_pandora(self):
        from wakfu_server import owned_story_traps, world_static
        from wakfu_server.application import owned_object_trial_dispatch
        from wakfu_server.interactive_publication import InteractivePublication

        path = PROFILE.parent / "eliocalypse-4827-horizon.controller.json"
        selected = json.loads(path.read_text())
        completed = {"horizon-prelude", "horizon-admitted", "horizon-defeat"}
        # The two native scene bodies and instance ordinal from fight 3698.
        iid = (1 << 57) + 1234
        pandora = -4503599626105979
        body = bytes.fromhex("000000531d0000099601fff0000000134b85")
        self.assertEqual(
            owned_story_mechanics.scenario_packet(selected, 21277, (pandora,)),
            (13411, body),
        )
        owner = dict(id=1830, map_id=1295, instance_id=iid, x=-223, y=-43, z=-80)
        db = Mock()
        db.execute.return_value.fetchone.return_value = dict(
            payload=dict(created_ms=500)
        )
        store = SimpleNamespace(
            connection=lambda: nullcontext(db), character=lambda *_: owner
        )
        runtime = SimpleNamespace(STORE=store, send_batch=Mock())
        publication = InteractivePublication(world_static.objects)
        connection = SimpleNamespace(interactive_publication=publication)
        state = SimpleNamespace(
            character=owner,
            account_id=1746,
            generation="lease",
            connection=connection,
            service="world",
            world_snapshot_pending=True,
        )
        session = SimpleNamespace(runtime=runtime, state=state)
        defer = owned_story_dispatch.defer_return_scene
        wait = owned_story_dispatch._waiting_for_return_scene
        with (
            patch.object(owned_object_trial_dispatch, "hydrate"),
            patch.object(owned_story_dispatch, "stage_ready", return_value=False),
            patch.object(owned_story_dispatch, "_configuration", return_value={}),
            patch.object(
                owned_story_controller, "_scope", return_value=(selected, completed)
            ),
            patch.object(
                owned_story_traps, "projection", return_value={"active": False}
            ),
            patch.object(owned_story_dispatch.time, "monotonic", return_value=100.0),
        ):
            self.assertFalse(
                defer(state, bytes.fromhex("000000531b0000099601fff0000000134b85"))
            )
            self.assertFalse(defer(state, body[:-1]))
            with patch.dict(owner, instance_id=iid + 1):
                self.assertFalse(defer(state, body))
            with patch.dict(owner, instance_id=0):
                self.assertFalse(defer(state, body))
            self.assertTrue(defer(state, body))
            owned_story_dispatch.hydrate(session, room_handoff=True)
            self.assertNotIn((13411, body), runtime.send_batch.call_args.args[2])
            self.assertTrue(wait(state, 99.9))
            publication.transform(
                struct.pack(">IH", 6, 13974)
                + struct.pack(">IHii", 14, 12318, -223, -43),
                owner,
            )
            owned_story_dispatch.hydrate(session)
            packets = runtime.send_batch.call_args.args[2]
            self.assertEqual([op for op, _ in packets], [12608, 13411])
            self.assertEqual(struct.unpack_from(">q", packets[0][1], 3)[0], pandora)
            self.assertEqual(packets[1], (13411, body))
            self.assertEqual(
                connection.pending_owned_story_scene, (iid, "horizon-return")
            )
            state.world_snapshot_pending = False
            owned_story_dispatch.hydrate(session)
            self.assertNotIn((13411, body), runtime.send_batch.call_args.args[2])
            self.assertTrue(wait(state, 143.49))
            self.assertFalse(wait(state, 143.5))
            self.assertNotIn("horizon-return", completed)

    def test_bovis_rescue_and_capture_only_resume_the_pending_victory_scene(self):
        for victory, callback, notice, event in (
            ("bovis-mimi-rescued", "bovis-mimi-rescue-outcome", 16341, 16159),
            ("bovis-boss-defeated", "bovis-capture-outcome", 16342, 16161),
        ):
            with self.subTest(event=event):
                self.assert_return_scene(
                    "bovis-lair-1002",
                    victory,
                    callback,
                    victory_event=notice,
                    scene_event=event,
                )

    def assert_return_scene(
        self, story, victory_step, callback, *, victory_event, scene_event, arguments=()
    ):
        import wakfu_server
        from wakfu_server import owned_story_traps
        from wakfu_server.application import owned_object_trial_dispatch

        root = PROFILE.parent
        selected = json.loads((root / f"{story}.json").read_text())
        native = json.loads((root / selected["native_sources"]["path"]).read_text())
        completed = set()
        for step in selected["steps"]:
            completed.add(step["id"])
            if step["id"] == victory_step:
                break
        character = dict(id=7, map_id=selected["map_id"], instance_id=99)
        state = SimpleNamespace(
            character=character,
            connection=SimpleNamespace(),
            generation="lease",
            service="world",
            account_id=3,
        )
        db = Mock()
        db.execute.return_value.fetchone.return_value = dict(
            payload=dict(created_ms=500)
        )
        store = SimpleNamespace(
            connection=lambda: nullcontext(db), character=lambda *_: character
        )
        runtime = SimpleNamespace(STORE=store, send_batch=Mock())
        session = SimpleNamespace(state=state, runtime=runtime)
        received = []
        runtime.send_batch.side_effect = lambda _, __, packets: received.extend(packets)
        with (
            patch.object(owned_object_trial_dispatch, "hydrate"),
            patch.object(owned_story_dispatch, "stage_ready", return_value=False),
            patch.object(owned_story_dispatch, "_configuration", return_value={}),
            patch.object(
                owned_story_dispatch,
                "_visible_ids",
                return_value={row["id"] for row in native["objects"]},
            ),
            patch.object(
                owned_story_controller, "_scope", return_value=(selected, completed)
            ),
            patch.object(owned_story_mechanics, "sources", return_value=native),
            # Use the pinned scene objects without importing the entire SQL catalog.
            patch.object(
                wakfu_server,
                "world_static",
                SimpleNamespace(objects=lambda _map_id: native["objects"]),
                create=True,
            ),
            patch.object(
                owned_story_traps, "projection", return_value={"active": False}
            ),
        ):
            victory = owned_story_mechanics.scenario_packet(selected, victory_event)
            scene = owned_story_mechanics.scenario_packet(
                selected, scene_event, arguments
            )
            hold = owned_story_dispatch.defer_return_scene
            self.assertFalse(hold(state, victory[1]))
            self.assertFalse(hold(state, scene[1][:-1]))
            with patch.dict(character, map_id=527):
                self.assertFalse(hold(state, scene[1]))
            if story == "bovis-lair-1002":
                other = 16159 if scene_event == 16161 else 16161
                wrong_scene = owned_story_mechanics.scenario_packet(selected, other)
                self.assertTrue(hold(state, wrong_scene[1]))
                owned_story_dispatch.hydrate(session)
                self.assertNotIn(wrong_scene, received)
                self.assertNotIn(scene, received)
            self.assertTrue(hold(state, scene[1]))
            state.world_snapshot_pending = True
            owned_story_dispatch.hydrate(session, room_handoff=True)
            owned_story_dispatch.hydrate(session, chunks={(2, -1)})
            self.assertNotIn(scene, received)
            waiting = owned_story_dispatch._waiting_for_return_scene
            self.assertTrue(waiting(state, 99.0))
            if scene_event in (19837, 21267):
                # A failed snapshot must neither consume the scene nor arm the
                # callback clock before the next successful publication.
                with patch.object(runtime, "send_batch", side_effect=OSError):
                    with self.assertRaises(OSError):
                        owned_story_dispatch.hydrate(session)
                self.assertFalse(hasattr(state.connection, "owned_story_return_timer"))
            with patch.object(
                owned_story_dispatch.time, "monotonic", return_value=100.0
            ):
                owned_story_dispatch.hydrate(session)
            state.world_snapshot_pending = False
            self.assertEqual(received.count(scene), 1)
            self.assertEqual(state.connection.pending_owned_story_scene, (99, callback))
            self.assertNotIn(callback, completed)
            owned_story_dispatch.hydrate(session)
            self.assertEqual(received.count(scene), 1)
            if scene_event == 19837:
                # The receipt at 0.5 s is long overdue. Only the 100 s loaded
                # delivery matters. A real callback can still finish early.
                self.assertEqual(scene[1], struct.pack(">BiiB", 0, 19837, 2341, 0))
                self.assertTrue(waiting(state, 145.5))
                self.assertTrue(waiting(state, 148.499))
                self.assertFalse(waiting(state, 148.5))
                self.assertNotIn(callback, completed)
            elif scene_event == 21267:
                self.assertEqual(scene[1], bytes.fromhex("00000053130000099500"))
                self.assertTrue(step["deadline_only"])
                self.assertTrue(waiting(state, 264.0))
                self.assertTrue(waiting(state, 267.0))
                self.assertFalse(waiting(state, 267.01))
                self.assertNotIn(callback, completed)
            else:
                state.connection.pending_owned_story_scene = None
                self.assertFalse(waiting(state, 100.1))

            for key, value in (("id", 8), ("instance_id", 100)):
                self.assertTrue(hold(state, scene[1]))
                with patch.dict(character, {key: value}):
                    owned_story_dispatch.hydrate(session)
            self.assertTrue(hold(state, scene[1]))
            state.generation = "replacement"
            owned_story_dispatch.hydrate(session)
            self.assertTrue(hold(state, scene[1]))
            completed.add(callback)
            owned_story_dispatch.hydrate(session)
            self.assertEqual(received.count(scene), 1)

    def test_temple_zone_boundary_packets_do_not_settle_or_show_an_error(self):
        selected = json.loads(PROFILE.read_text())
        character = dict(
            id=7, account_id=3, map_id=887, instance_id=99, x=0, y=-64, z=13
        )
        store = SimpleNamespace(
            connection=lambda: nullcontext(object()),
            character=lambda *_: character,
            now=lambda: datetime(2026, 11, 17, tzinfo=timezone.utc),
        )

        def activate(object_id, action, parameter=0):
            return owned_story_dispatch.interact(
                store,
                3,
                "lease",
                character,
                struct.pack(">qHH", object_id, action, parameter),
                loaded=True,
                blocked=False,
            )

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(
                owned_story_controller, "_scope", return_value=(selected, set())
            ),
            patch.object(owned_story_controller, "pending_scene", return_value=None),
            patch.object(owned_story_controller, "interact") as settle,
            patch.object(owned_story_controller, "on_zone_trigger") as trigger,
            patch.object(owned_companion_rescue, "admit", return_value=[]),
        ):
            for action in (9, 10):
                self.assertIsNone(activate(23540, action))
            for request in ((23540, 10, 1), (23540, 0, 0), (23583, 9, 0)):
                with self.subTest(request=request):
                    with self.assertRaisesRegex(
                        ValueError, "no unique native descriptor"
                    ):
                        activate(*request)
            settle.assert_not_called()
            trigger.assert_not_called()

    def test_ambient_palace_zone_edges_leave_the_walk_and_story_untouched(self):
        selected = json.loads(
            PROFILE.with_name("nations-mechamummy-palace-1084.json").read_text()
        )
        native = owned_story_mechanics.sources(selected)
        configuration = dict(topology=dict(owned_story_controller=selected))
        state = SimpleNamespace(
            opcode=12870,
            character=dict(id=7, map_id=1084, instance_id=99),
            connection=SimpleNamespace(),
        )
        runtime = SimpleNamespace(
            STORE=SimpleNamespace(connection=lambda: nullcontext(object())),
            flush_positions=Mock(),
            send=Mock(),
        )
        session = SimpleNamespace(state=state, runtime=runtime)
        with (
            patch.object(
                owned_story_dispatch, "_configuration", return_value=configuration
            ),
            patch.object(owned_story_dispatch, "interact") as interact,
            patch.object(owned_story_controller, "on_zone_trigger") as trigger,
        ):
            for source in (26797, 26798, 26807):
                self.assertNotIn(source, {row["id"] for row in native["objects"]})
                for edge in (9, 10):
                    state.body = struct.pack(">qHH", source, edge, 0)
                    self.assertTrue(owned_story_dispatch.handle_interaction(session))
            runtime.flush_positions.assert_not_called()
            runtime.send.assert_not_called()
            interact.assert_not_called()
            trigger.assert_not_called()

        boundary = owned_story_dispatch._zone_boundary
        for request in (
            (26797, 9, 1),
            (26797, 0, 0),
            (26829, 9, 0),
            (26829, 17, 0),
            (23540, 9, 0),
            (999999, 10, 0),
        ):
            with self.subTest(request=request):
                self.assertFalse(boundary(selected, 1084, *request))
        with patch.object(
            owned_story_mechanics,
            "sources",
            return_value=dict(native, programs={"26797": {}}),
        ):
            self.assertFalse(boundary(selected, 1084, 26797, 9, 0))

    def test_vessel_walkon_preserves_only_the_pending_attack_once(self):
        from wakfu_server.application.session_actor_approach import ActorApproachMixin
        from wakfu_server.application.session_dispatch import SessionDispatchMixin
        from wakfu_server.application.session_private_scenes import PrivateScenesMixin
        from wakfu_server.application.dispatch_result import DispatchResult

        class Session(SessionDispatchMixin, PrivateScenesMixin, ActorApproachMixin):
            pass

        story = json.loads(PROFILE.with_name("zinit-vessel-1121.v2.json").read_text())
        configuration = dict(topology=dict(owned_story_controller=story))
        walkon = struct.pack(">qHH", 28097, 5, 0)
        sword = struct.pack(">qiihB", -7, 311, -65, 0, 0)
        pending = dict(
            generation="lease",
            identity=(7, 1121, 99),
            position=(310, -65, 0),
            opcode=13130,
            body=sword,
            due=10,
        )
        session = Session()
        state = session.state = SimpleNamespace(
            service="world",
            loaded=True,
            connection=SimpleNamespace(),
            character=dict(
                id=7, account_id=3, map_id=1121, instance_id=99, x=310, y=-65, z=0
            ),
            account_id=3,
            generation="lease",
            opcode=12870,
            body=walkon,
            pending_actor_approach=pending,
            artifact_action_request=False,
            ranch_session=None,
            fight=None,
            spectator_session=None,
            environment_ticket=None,
        )
        session.runtime = SimpleNamespace(
            STORE=SimpleNamespace(connection=lambda: nullcontext(object())),
            POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
            COMBAT_TEST=True,
            GUILD_REQUEST_OPCODES=(),
            flush_positions=Mock(),
            send=Mock(),
        )
        session.prepare_rift_start = Mock(return_value=None)
        session.bind_input = lambda key, value: value
        session.environment_blocked = lambda: False
        session.prepare_request = Mock(return_value=DispatchResult.FALLTHROUGH)
        attacks = []
        session.handle_encounter_start = lambda: attacks.append(
            (state.opcode, state.body)
        )
        with (
            patch.object(
                owned_story_dispatch, "_configuration", return_value=configuration
            ),
            patch.object(
                owned_story_dispatch, "interact", return_value=None
            ) as interact,
            patch(
                "wakfu_server.owned_story_object_operations.begin", return_value=False
            ),
            patch(
                "wakfu_server.application.session_actor_approach.time.monotonic",
                return_value=9,
            ) as clock,
        ):
            for _ in range(2):
                session.dispatch_request()
                self.assertIs(state.pending_actor_approach, pending)
                session.resume_actor_approach()
            self.assertEqual(attacks, [])
            interact.assert_not_called()
            session.runtime.flush_positions.assert_not_called()
            clock.return_value = 10
            session.resume_actor_approach()
            session.resume_actor_approach()
            self.assertEqual(attacks, [(13130, sword)])
            self.assertIsNone(state.pending_actor_approach)
            self.assertEqual((state.opcode, state.body), (12870, walkon))
            for body in (
                struct.pack(">qHH", 28097, 5, 1),
                struct.pack(">qHH", 28098, 0, 0),
            ):
                state.body = body
                state.pending_actor_approach = pending
                session.dispatch_request()
                self.assertIsNone(state.pending_actor_approach)
            state.body = walkon
            state.pending_actor_approach = dict(pending, opcode=13222)
            session.dispatch_request()
            self.assertIsNone(state.pending_actor_approach)

    def test_wild_camp_cave_walkon_echo_leaves_the_walk_and_victory_untouched(self):
        configuration = json.loads(
            PROFILE.with_name(
                "zinit-wild-camp-cave-1138.configuration.json"
            ).read_text()
        )
        story = configuration["topology"]["owned_story_controller"]
        native = owned_story_mechanics.sources(story)
        source = next(row for row in native["objects"] if row["id"] == 27577)
        self.assertEqual((source["type"], source["map_id"]), ("PositionTrigger", 1138))
        self.assertNotIn("27577", native["programs"])
        state = SimpleNamespace(
            opcode=12870,
            body=struct.pack(">qHH", 27577, 5, 0),
            character=dict(id=7, map_id=1138, instance_id=99),
            connection=SimpleNamespace(),
        )
        runtime = SimpleNamespace(
            STORE=SimpleNamespace(connection=lambda: nullcontext(object())),
            flush_positions=Mock(),
            send=Mock(),
        )
        session = SimpleNamespace(state=state, runtime=runtime)
        with (
            patch.object(
                owned_story_dispatch, "_configuration", return_value=configuration
            ),
            patch.object(owned_story_dispatch, "interact") as interact,
            patch.object(owned_story_controller, "_settle") as settle,
        ):
            for _ in range(2):
                self.assertTrue(owned_story_dispatch.handle_interaction(session))
            runtime.flush_positions.assert_not_called()
            runtime.send.assert_not_called()
            interact.assert_not_called()
            settle.assert_not_called()

        boundary = owned_story_dispatch._zone_boundary
        self.assertFalse(
            boundary(story, 1138, 27577, 5, 0, trials={"sources": [source]})
        )
        for request in (
            (1138, 27577, 0, 0),
            (1138, 27577, 9, 0),
            (1138, 27577, 5, 1),
            (1118, 27577, 5, 0),
            (1138, 27545, 5, 0),
            (1138, 999999, 5, 0),
        ):
            with self.subTest(request=request):
                self.assertFalse(boundary(story, *request))
        for changed in (
            dict(native, programs={"27577": {}}),
            dict(native, objects=[dict(source, map_id=1118)]),
            dict(
                native,
                objects=[dict(source, type="GenericActivableInteractiveElement")],
            ),
        ):
            with patch.object(owned_story_mechanics, "sources", return_value=changed):
                self.assertFalse(boundary(story, 1138, 27577, 5, 0))
        for changed in (
            dict(
                story,
                steps=[*story["steps"], dict(kind="interactive", reference=27577)],
            ),
            dict(story, native_transfers=[dict(source_id=27577)]),
        ):
            with patch.object(owned_story_mechanics, "sources", return_value=native):
                self.assertFalse(boundary(changed, 1138, 27577, 5, 0))

    def test_occullege_passive_walkon_does_not_interact_or_unlock_a_portal(self):
        config = json.loads(
            PROFILE.with_name(
                "huppermage-occullege-1029.configuration.json"
            ).read_text()
        )
        story = config["topology"]["owned_story_controller"]
        state = SimpleNamespace(
            opcode=12870,
            character=dict(id=1830, map_id=1029, instance_id=99),
            connection=SimpleNamespace(),
        )
        runtime = SimpleNamespace(
            STORE=SimpleNamespace(connection=lambda: nullcontext(object())),
            flush_positions=Mock(),
            send=Mock(),
        )
        session = SimpleNamespace(state=state, runtime=runtime)
        with (
            patch.object(owned_story_dispatch, "_configuration", return_value=config),
            patch.object(owned_story_dispatch, "interact") as interact,
            patch.object(owned_story_controller, "_settle") as settle,
        ):
            state.body = bytes.fromhex("000000000000665b00050000")
            self.assertTrue(owned_story_dispatch.handle_interaction(session))
            for source in (26203, 26204, 26206, 26207, 26208):
                state.body = struct.pack(">qHH", source, 5, 0)
                self.assertTrue(owned_story_dispatch.handle_interaction(session))
            runtime.flush_positions.assert_not_called()
            runtime.send.assert_not_called()
            interact.assert_not_called()
            settle.assert_not_called()

        boundary = owned_story_dispatch._zone_boundary
        for source in (26277, 26278, 26279, 26280):
            self.assertFalse(boundary(story, 1029, source, 5, 0))
        for args in ((26203, 5, 1), (26203, 0, 0), (26203, 9, 0), (26205, 5, 0)):
            self.assertFalse(boundary(story, 1029, *args))
        self.assertFalse(
            boundary(
                story,
                1029,
                26203,
                5,
                0,
                trials=dict(sources=[], map_id=1029, trials=[]),
            )
        )
        linked = dict(story, native_links=[dict(source_id=26203)])
        native = owned_story_mechanics.sources(story)
        with patch.object(owned_story_mechanics, "sources", return_value=native):
            self.assertFalse(boundary(linked, 1029, 26203, 5, 0))
        with patch.object(
            owned_story_mechanics,
            "sources",
            return_value=dict(native, programs={"26203": {}}),
        ):
            self.assertFalse(boundary(story, 1029, 26203, 5, 0))

    def test_heart_checkpoint_walkon_reports_leave_progress_to_movement(self):
        from wakfu_server import owned_object_trials as trials
        from wakfu_server.application import owned_object_trial_dispatch

        def profile(suffix):
            return json.loads(
                PROFILE.with_name(f"nations-heart-1102{suffix}.json").read_text()
            )

        story, trial = profile(""), profile(".trials")
        configuration = dict(
            topology=dict(
                owned_story_controller=story,
                owned_object_trials=trial,
            )
        )
        character = dict(id=7, map_id=1102, instance_id=99)
        state = SimpleNamespace(
            opcode=12870,
            character=character,
            account_id=3,
            generation="lease",
            connection=SimpleNamespace(owned_object_trials_active=True),
        )
        runtime = SimpleNamespace(
            STORE=SimpleNamespace(
                connection=lambda: nullcontext(object()),
                character=lambda *_: character,
            ),
            POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
            flush_positions=Mock(),
            send=Mock(),
        )
        session = SimpleNamespace(
            state=state, runtime=runtime, environment_blocked=lambda: False
        )
        with (
            patch.object(
                owned_object_trial_dispatch,
                "_configuration",
                return_value=configuration,
            ),
            patch.object(
                owned_story_dispatch, "_configuration", return_value=configuration
            ),
            patch.object(owned_story_dispatch, "interact") as interact,
            patch.object(trials, "interact") as trial_interact,
        ):
            for source in (27427, 27428):
                state.body = struct.pack(">qHH", source, 5, 0)
                for _ in range(2):
                    self.assertTrue(owned_story_dispatch.handle_interaction(session))
            interact.assert_not_called()
            trial_interact.assert_not_called()
            runtime.send.assert_not_called()

        boundary = owned_story_dispatch._zone_boundary
        for request in ((27427, 5, 1), (27427, 9, 0), (27428, 0, 0), (27379, 5, 0)):
            with self.subTest(request=request):
                self.assertFalse(boundary(story, 1102, *request, trials=trial))
        self.assertFalse(boundary(story, 1102, 27427, 5, 0))
        self.assertFalse(
            boundary(story, 1102, 27427, 5, 0, trials=dict(trial, trials=[]))
        )
        native = owned_story_mechanics.sources(story)
        with patch.object(
            owned_story_mechanics,
            "sources",
            return_value=dict(native, programs={"27427": {}}),
        ):
            self.assertFalse(boundary(story, 1102, 27427, 5, 0, trials=trial))

    def test_frigost_private_cargo_chest_reaches_the_timed_supply_handler(self):
        from wakfu_server import dungeon_runtime, quest_chest_supplies, world_static
        from wakfu_server.application.session_private_scenes import PrivateScenesMixin

        config = json.loads(
            (PROFILE.parent / "frigost-pirates-529.configuration.json").read_text()
        )
        rules = json.loads(
            (
                PROFILE.parent.parent
                / "quest_chest_supply_profiles/frigost-stolen-cargo.json"
            ).read_text()
        )["rules"]
        rows = {
            (rule["map_id"], rule["object_id"]): dict(
                rule=rule, sealed=True, sha256=quest_chest_supplies.digest(rule)
            )
            for rule in rules
        }
        db = Mock()

        def lookup(sql, parameters=()):
            cursor = Mock()
            cursor.fetchone.return_value = (
                rows.get(parameters) if "FROM quest_chest_supply_rules" in sql else None
            )
            return cursor

        db.execute.side_effect = lookup
        session = Mock()
        session.runtime.world_static = world_static
        session.runtime.STORE.connection.return_value = nullcontext(db)
        session.environment_actor_is_hero.return_value = False
        session.environment_blocked.return_value = False
        character = dict(id=7, map_id=529, instance_id=99, x=-2, y=-13, z=0)
        body = struct.pack(">qHH", 18181, 22, 0)
        session.state = SimpleNamespace(
            opcode=12870,
            character=character,
            body=body,
            account_id=8,
            generation=9,
            connection=SimpleNamespace(),
            loaded=True,
            environment_ticket=None,
            fight=None,
            spectator_session=None,
            combat_session=None,
            bag_session=None,
        )
        token = dict(kind="quest_chest_supply", token="cargo")
        with (
            patch.object(owned_story_dispatch, "_configuration", return_value=config),
            patch.object(
                dungeon_runtime,
                "configuration_for_instance",
                return_value=(None, config),
            ),
            patch.object(owned_story_dispatch, "interact") as generic,
            patch.object(
                quest_chest_supplies,
                "begin",
                return_value=dict(
                    character=character,
                    token=token,
                    packets=[],
                    replay=False,
                ),
            ) as begin,
        ):
            PrivateScenesMixin.handle_world_interaction(session)
            generic.assert_not_called()
            begin.assert_called_once_with(
                session.runtime.STORE,
                8,
                9,
                character,
                body,
                loaded=True,
                blocked=False,
                is_hero=False,
            )
            self.assertEqual(session.state.paid_container_ticket, token)
        matches = quest_chest_supplies.owns_story_action
        for rule in rules:
            self.assertTrue(
                matches(db, config, 529, struct.pack(">qHH", rule["object_id"], 22, 0))
            )
        for request in (
            body[:-1],
            struct.pack(">qHH", 18181, 0, 0),
            struct.pack(">qHH", 18181, 22, 1),
            struct.pack(">qHH", 18188, 22, 0),
        ):
            self.assertFalse(matches(db, config, 529, request))
        other = dict(config, route=dict(config["route"], destination_id=1122))
        self.assertFalse(matches(db, other, 529, body))
        rows[529, 18181]["sealed"] = False
        with self.assertRaisesRegex(ValueError, "publication changed"):
            matches(db, config, 529, body)

    def test_nileza_chest_reaches_the_published_generic_reward_handler(self):
        configuration = {
            "topology": {"owned_story_controller": {"id": "frigost-nileza-vault"}},
        }
        state = SimpleNamespace(
            opcode=12870,
            character={"map_id": 524, "instance_id": 99},
            body=struct.pack(">qHH", 18088, 0, 0),
            connection=SimpleNamespace(),
        )
        runtime = SimpleNamespace(
            STORE=SimpleNamespace(connection=lambda: nullcontext(object())),
        )
        session = SimpleNamespace(state=state, runtime=runtime)
        with patch.object(
            owned_story_dispatch, "_configuration", return_value=configuration
        ):
            self.assertFalse(owned_story_dispatch.handle_interaction(session))

    def test_literal_prison_door_requires_native_open_victory_and_key(self):
        from wakfu_server import world_static
        from wakfu_server.achievements import storage

        profiles = PROFILE.parent
        selected = json.loads((profiles / "whisper-prison-1299.json").read_text())
        native = json.loads(
            (profiles / "whisper-prison-1299.native.v1.json").read_text()
        )
        character = dict(
            id=7,
            account_id=3,
            map_id=1299,
            instance_id=99,
            x=-15,
            y=0,
            z=0,
            inventory_items=[],
        )
        completed = {"prison-arrival"}
        db = object()
        store = SimpleNamespace(
            connection=lambda: nullcontext(db),
            character=lambda *_: character,
            now=lambda: datetime(2026, 11, 17, tzinfo=timezone.utc),
        )

        def activate(action):
            return owned_story_dispatch.interact(
                store,
                3,
                "lease",
                character,
                struct.pack(">qHH", 16328, action, 0),
                loaded=True,
                blocked=False,
            )

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(
                owned_story_controller, "_scope", return_value=(selected, completed)
            ),
            patch.object(owned_story_controller, "pending_scene", return_value=None),
            patch.object(world_static, "objects", return_value=native["objects"]),
            patch.object(owned_story_mechanics, "sources", return_value=native),
            patch.object(storage, "record_event", return_value=True) as receipt,
        ):
            result = activate(17)
            self.assertFalse(result["applied"])
            self.assertEqual(
                result["packets"],
                [
                    (13411, struct.pack(">BiiB", 0, 11274, 1450, 0)),
                ],
            )

            character["quest_items"] = [
                dict(character_id=7, reference=14553, quantity=1)
            ]
            with self.assertRaisesRegex(ValueError, "Complete the current room"):
                activate(17)
            receipt.assert_not_called()

            completed.add("prison-general-victory")
            with self.assertRaises(ValueError):
                activate(18)
            self.assertTrue(activate(17)["applied"])
            receipt.assert_called_once()
            self.assertEqual(
                receipt.call_args.args[2],
                "owned-story:whisper-prison-1299:99:prison-door-open",
            )
            self.assertEqual(character["quest_items"][0]["quantity"], 1)

    def test_school_dresser_uses_verified_clue_descriptor_and_qualifies_room_start(
        self,
    ):
        selected = json.loads(
            (
                Path(__file__).parents[1]
                / "wakfu_server/maps/owned_story_profiles/huppermage-store-1024.json"
            ).read_text()
        )
        native = json.loads(
            (
                Path(__file__).parents[1]
                / "wakfu_server/maps/owned_story_profiles/huppermage-store-1024.native.v1.json"
            ).read_text()
        )
        character = dict(
            id=7, account_id=3, map_id=1024, instance_id=99, x=-1, y=-10, z=0
        )
        db = object()
        completed = set()
        store = SimpleNamespace(
            connection=lambda: nullcontext(db),
            character=Mock(return_value=character),
            now=lambda: datetime(2026, 11, 17, tzinfo=timezone.utc),
        )
        from wakfu_server import world_static
        from wakfu_server.achievements import storage, owned_quest_encounters

        def record_event(_db, _owner, _key, payload):
            completed.add(payload["step"])
            return True

        source = native["reviewed_clue_source"]["source"]
        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(
                owned_story_controller,
                "_scope",
                side_effect=[
                    (selected, set()),
                    (selected, set()),
                    (selected, set()),
                    (selected, completed),
                ],
            ),
            patch.object(owned_story_controller, "pending_scene", return_value=None),
            patch.object(world_static, "objects", return_value=native["objects"]),
            patch.object(storage, "record_event", side_effect=record_event),
            patch.object(
                storage,
                "load_locked",
                return_value={"running": [2784], "completed": []},
            ),
            patch.object(
                owned_quest_encounters,
                "_advance",
                return_value=[(12345, b"objective 5616")],
            ) as advance,
            patch.object(owned_story_mechanics, "allowed", return_value=True),
            patch.object(
                owned_story_mechanics, "_presentation_claim", return_value=True
            ),
            patch.object(
                owned_story_mechanics,
                "authorize_action",
                wraps=owned_story_mechanics.authorize_action,
            ) as authorize,
        ):
            result = owned_story_dispatch.interact(
                store,
                account_id=3,
                generation="generation",
                location=character,
                body=struct.pack(">qHH", 26251, 0, 0),
                loaded=True,
                blocked=False,
            )

        self.assertEqual(source["id"], 26251)
        self.assertEqual(result["step"], "store-clue-inspected")
        self.assertTrue(result["handled"])
        self.assertEqual(result["packets"][0], (12345, b"objective 5616"))
        self.assertEqual(result["packets"][1][0], 13411)
        self.assertEqual(completed, {"store-clue-inspected"})
        self.assertIn(
            "store-clue-inspected", selected["automatic_room_start"]["requires"]
        )
        authorize.assert_called_once()
        self.assertEqual(authorize.call_args.args[4:], (26251, 0))
        advance.assert_called_once()
        self.assertEqual(advance.call_args.args[4], 5616)

    def test_result_reloads_the_committed_position_before_projecting_scene_state(self):
        old = dict(id=7, account_id=3, instance_id=99, map_id=887, x=4, y=2, z=0)
        fresh = dict(old, x=-15, y=-21)
        selected = {"id": "temple"}
        store = SimpleNamespace(character=Mock(return_value=fresh))
        outcome = dict(applied=True, packets=[(13530, b"moved")])
        with (
            patch.object(
                owned_story_controller, "_scope", return_value=(selected, {"done"})
            ) as scope,
            patch.object(
                owned_story_controller, "pending_scene", return_value=(99, 14265)
            ),
        ):
            result = owned_story_dispatch._result(object(), store, old, outcome)

        store.character.assert_called_once_with(3, 7, unittest.mock.ANY)
        self.assertIs(result["character"], fresh)
        self.assertEqual(result["pending_scene"], (99, 14265))
        scope.assert_called_once()
        self.assertEqual(scope.call_args.args[2], fresh)

    def test_cage_visuals_precede_rescue_and_rescue_ignores_completed_room_step(self):
        selected = json.loads(PROFILE.read_text())
        rescue_policy = owned_companion_rescue.policy(selected)
        completed = {"knight-cage"}
        character = dict(
            id=7,
            account_id=3,
            map_id=887,
            instance_id=99,
            x=5,
            y=-59,
            z=12,
        )
        db = object()
        store = SimpleNamespace(
            connection=lambda: nullcontext(db),
            character=Mock(return_value=character),
            now=lambda: datetime(2026, 11, 15, tzinfo=timezone.utc),
        )
        events = []
        admitted = [(12344, b"admitted")]
        visuals = [(13411, b"native cage visuals")]
        rescued = [(13832, b"rescue completion")]

        def record_admit(*args):
            events.append("admit")
            return admitted

        def record_visuals(*args):
            events.append("visuals")
            return visuals

        def record_rescue(*args):
            events.append("rescue")
            return rescued

        def record_controller(*args, **kwargs):
            events.append("room controller")
            return dict(applied=False, packets=[], step=None)

        with (
            patch("wakfu_server.paid_containers._leased_owner"),
            patch("wakfu_server.environment_interactions._guard"),
            patch("wakfu_server.simple_item_actions._idle"),
            patch.object(
                owned_story_controller,
                "_scope",
                return_value=(selected, completed),
            ),
            patch.object(owned_story_controller, "pending_scene", return_value=None),
            patch.object(owned_companion_rescue, "policy", return_value=rescue_policy),
            patch.object(
                owned_companion_rescue, "admit", side_effect=record_admit
            ) as admit,
            patch.object(
                owned_story_mechanics, "object_visuals", side_effect=record_visuals
            ),
            patch.object(
                owned_companion_rescue, "interact", side_effect=record_rescue
            ) as rescue,
            patch.object(
                owned_story_controller, "interact", side_effect=record_controller
            ),
        ):
            result = owned_story_dispatch.interact(
                store,
                account_id=3,
                generation="generation",
                location=character,
                body=struct.pack(">qHH", 23583, 0, 0),
                loaded=True,
                blocked=False,
            )

        self.assertEqual(events, ["admit", "visuals", "rescue", "room controller"])
        admit.assert_called_once()
        rescue.assert_called_once()
        self.assertEqual(result["packets"], visuals + admitted + rescued)
        self.assertTrue(result["handled"])


if __name__ == "__main__":
    unittest.main()
