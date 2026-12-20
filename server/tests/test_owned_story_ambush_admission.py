"""One-use tickets retain only reviewed owned-room ambush starting poses."""

from copy import deepcopy
from contextlib import contextmanager, nullcontext
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server import owned_story_ambush_admission as admission
from wakfu_server import owned_story_auto_start


class OwnedStoryAmbushAdmissionTests(unittest.TestCase):
    def setUp(self):
        # Reuse the pinned School configuration, exact native formation and
        # readiness receipt exercised by the existing auto-start fixture.
        from test_owned_story_auto_start import Cursor, OwnedStoryAutoStartTests

        self.base = OwnedStoryAutoStartTests(
            "test_loaded_sole_owner_queues_only_the_durable_native_group"
        )
        self.base.setUp()
        self.session = self.base.session
        self.state = self.base.state
        self.store = self.base.store
        self.configuration = self.base.configuration
        self.selected = self.base.selected
        self.group = dict(self.base.group, key=(1030, 501, 701))
        self.cursor_type = Cursor
        self.state.selected_group = self.group
        self.state.body = b""
        self.state.connection = SimpleNamespace(
            owned_story_auto_frontier=("huppermage-platform-1030", 1)
        )

    def _queue(self):
        with patch(
            "wakfu_server.dungeon_runtime_config.pinned_configuration",
            return_value=self.configuration,
        ):
            self.assertTrue(
                owned_story_auto_start.queue(
                    self.session, self.group, configuration=self.configuration
                )
            )
        self.state.body = self.state.pending_guardian_attack
        return self.state.owned_story_ambush_admission

    def _consume(self):
        with self._admission_scope():
            return admission.consume(self.session)

    def test_adjacent_sword_after_defeat_queues_one_fresh_ticket(self):
        import json
        from test_owned_story_auto_start import PROFILE
        from wakfu_server import owned_story_controller as controller
        from wakfu_server.application.session_combat_admission import (
            CombatAdmissionMixin,
        )
        from wakfu_server.application.dispatch_result import DispatchResult

        path = PROFILE.with_name("wild-estate-excavation-713.configuration.json")
        self.configuration = self.base.configuration = json.loads(path.read_text())
        self.selected = self.base.selected = controller.policy(self.configuration)
        self.base.story_receipt.update(
            step="excavation-equipment",
            profile_sha256=controller._digest(self.selected),
        )
        state, runtime = self.state, self.session.runtime
        target = dict(id=-7101, ref=2765, x=4, y=-1, z=0, map_id=713, instance_id=501)
        self.group.update(key=(713, 501, 701), members=[target])
        self.base.group = self.group
        self.base.durable_group.update(
            asset_map_id=713, members=[dict(target)], room_order=1
        )
        self.base.character.update(map_id=713, x=5, y=-1, z=0, hp=659)
        state.character = dict(self.base.character)
        state.route, state.opcode = 3, 13130
        attack = struct.pack(">qiihB", target["id"], 4, -1, 0, 0)
        state.body = attack
        self.base.previous_encounter = {"status": "defeat"}
        self.assertFalse(owned_story_auto_start.queue_adjacent_retry(self.session))
        self.assertFalse(self.base.call_queue())  # Rest prompt, no forced retry.
        self.assertFalse(self.base.call_queue())
        waiting = state.connection.owned_story_deck_retry
        self.assertIsNotNone(waiting)

        for body in (
            attack[:-1],
            attack[:-1] + b"\x01",
            struct.pack(">qiihB", target["id"], 5, -1, 0, 0),
            struct.pack(">qiihB", target["id"] - 1, 4, -1, 0, 0),
        ):
            state.body = body
            self.assertFalse(owned_story_auto_start.queue_adjacent_retry(self.session))
        state.body = attack
        for field, value in (
            ("route", 0),
            ("account_id", 91),
            ("owned_story_ambush_admission", {"generation": "stale"}),
            ("pending_guardian_attack", b"queued"),
        ):
            with patch.object(state, field, value, create=True):
                self.assertFalse(
                    owned_story_auto_start.queue_adjacent_retry(self.session)
                )
        with patch.dict(state.character, hp=0):
            self.assertFalse(owned_story_auto_start.queue_adjacent_retry(self.session))
        with patch.dict(state.character, x=6):
            state.connection.owned_story_deck_retry = (waiting[0], (713, 6, -1, 0))
            self.assertFalse(owned_story_auto_start.queue_adjacent_retry(self.session))
        state.connection.owned_story_deck_retry = waiting

        state.rift_start_run = state.encounter_world_action = None
        state.bag_session = state.ranch_session = None
        runtime.PLANTINGS, runtime.HARVESTS = Mock(), Mock()
        runtime.COMBAT_GROUPS = SimpleNamespace(lock=nullcontext())
        runtime.combat_group_for_target = Mock(return_value=self.group)
        with patch(
            "wakfu_server.dungeon_runtime_config.pinned_configuration",
            return_value=self.configuration,
        ), patch(
            "wakfu_server.dungeon_runtime.configuration_for_instance",
            return_value=(None, self.configuration),
        ):
            for status in ("aborted", "active", "victory", None):
                self.base.previous_encounter = {"status": status} if status else None
                self.assertFalse(
                    owned_story_auto_start.queue_adjacent_retry(self.session)
                )
            self.base.previous_encounter = {"status": "defeat"}
            with patch.dict(self.base.durable_group, status="fighting"):
                self.assertFalse(
                    owned_story_auto_start.queue_adjacent_retry(self.session)
                )
            with patch.dict(
                owned_story_auto_start._RETRY_SPEAKERS,
                {(self.selected["id"], 1): ("speaker", 2502)},
            ):
                self.assertFalse(
                    owned_story_auto_start.queue_adjacent_retry(self.session)
                )
            self.assertIsNone(state.pending_guardian_attack)
            self.assertEqual(
                CombatAdmissionMixin.handle_encounter_start(self.session),
                DispatchResult.CONTINUE,
            )
        self.assertEqual(state.pending_guardian_attack, attack)
        self.assertIsNone(state.connection.owned_story_deck_retry)
        self.assertIsNone(state.fight)
        # Only the server's queued round trip can consume this ticket.
        state.route, state.body = 0, state.pending_guardian_attack
        state.pending_guardian_attack = None
        self.assertEqual(self._consume(), (5, -1, 0))
        self.assertIsNone(state.owned_story_ambush_admission)
        with self.assertRaisesRegex(ValueError, "issued native group"):
            self._consume()

    @contextmanager
    def _admission_scope(self):
        original_execute = self.base.db.execute

        def execute(query, params=None):
            if (
                "SELECT r.group_id,r.asset_map_id,r.room_order,g.members,g.status"
                in query
            ):
                return self.cursor_type(dict(self.base.durable_group, room_order=1))
            return original_execute(query, params)

        with patch.object(self.base.db, "execute", side_effect=execute), patch(
            "wakfu_server.owned_story_controller.recognizes_instance",
            return_value=True,
        ), patch(
            "wakfu_server.dungeon_runtime.configuration_for_instance",
            return_value=(None, self.configuration),
        ), patch(
            "wakfu_server.owned_story_controller._scope",
            return_value=(self.selected, {self.base.story_receipt["step"]}),
        ):
            yield

    def test_restarted_solo_trial_retries_at_its_arrival_after_fresh_approach(self):
        import json
        from test_owned_story_auto_start import PROFILE
        from wakfu_server import owned_story_controller as controller
        from wakfu_server.combat_geometry import published_geometry
        from wakfu_server.combat_placement_cells import generate

        config = json.loads(
            PROFILE.with_name("huppermage-seed-1018.configuration.json").read_text()
        )
        self.configuration = self.base.configuration = config
        self.selected = self.base.selected = controller.policy(config)
        self.base.story_receipt.update(
            step="seed-ready", profile_sha256=controller._digest(self.selected)
        )
        target = dict(id=-700, ref=3907, x=0, y=-40, z=-8, map_id=1018, instance_id=501)
        self.group.update(members=[target], key=(1018, 501, 701))
        self.base.group = self.group
        self.base.durable_group.update(asset_map_id=1018, members=[target])
        self.base.previous_encounter = {"status": "aborted"}
        self.base.character.update(map_id=1018, x=0, y=-27, z=-8, hp=0)
        self.state.character = dict(self.base.character)
        self.assertFalse(self.base.call_queue())  # Rest after an interrupted fight.
        self.assertFalse(self.base.call_queue())
        self.assertIsNone(self.state.pending_guardian_attack)
        self.state.character.update(y=-39, hp=35)
        self.base.character.update(self.state.character)
        self.assertEqual(self._queue()["pose"]["y"], -39)
        placement = self._consume()
        self.assertEqual(placement, (0, -27, -8))
        owner = admission.placement_character(self.state.character, placement)
        self.assertEqual(owner["hp"], 35)
        self.assertEqual(self.state.character["y"], -39)
        self.assertEqual(owner["y"], -27)
        cells = set(map(tuple, config["topology"]["rooms"][0]["cells"]))
        edges = [
            (a, b)
            for a, b in published_geometry(1018).edges
            if a in cells and b in cells
        ]
        for team in (0, 1):
            zones = generate(
                cells,
                edges,
                {team: [placement], 1 - team: [(0, -40, -8)]},
                slots_per_team=12,
                variation_seed=(3230 << 31) | 1,
            )
            self.assertIn(placement, zones[team])
            self.assertTrue(all(abs(x) + abs(y + 40) > 1 for x, y, z in zones[team]))
        with self.assertRaisesRegex(ValueError, "issued native group"):
            self._consume()
        for difficulty in ("discovery", "intermediate", "expert"):
            path = PROFILE.with_name(
                f"huppermage-sokoban-{difficulty}-1019.configuration.json"
            )
            board = json.loads(path.read_text())
            room = board["topology"]["rooms"][0]
            self.assertEqual(
                admission._placement(controller.policy(board), room, board, (0, 0, 0)),
                tuple(room["anchor"]),
            )

    def test_rejected_durable_ambush_aborts_and_waits_for_movement(self):
        from wakfu_server.application.session_combat_admission import (
            CombatAdmissionMixin,
        )
        from wakfu_server.dungeon_fight_binding import abort_room_encounter

        state = self.state
        runtime = self.session.runtime
        self._queue()
        state.pending_guardian_attack = None
        state.rift_start_run = state.encounter_world_action = None
        state.bag_session = state.ranch_session = None
        state.group_lease = None
        state.service = "world"
        runtime.PLANTINGS, runtime.HARVESTS = Mock(), Mock()
        runtime.COMBAT_GROUPS = SimpleNamespace(lock=nullcontext())
        runtime.combat_group_for_target = Mock(return_value=self.group)
        runtime.DUNGEON_ROOM_RUNTIME_AVAILABLE = True
        runtime.record, runtime.send, runtime.wire = Mock(), Mock(), Mock()
        runtime.release_groups = Mock()

        def fail_after_allocation(members):
            # At the harness boundary after real ticket consumption, simulate
            # placement failing between identity allocation and fight creation.
            self.assertIsNone(state.owned_story_ambush_admission)
            self.assertEqual(members, tuple(self.group["members"]))
            state.group_lease = object()
            state.durable_fight_id = 3104
            raise ValueError("No legal placement cell")

        with self._admission_scope(), patch(
            "wakfu_server.achievements.source_quest_encounters.candidate_monsters",
            side_effect=fail_after_allocation,
        ), patch("wakfu_server.fight_store.abort") as abort:
            CombatAdmissionMixin.handle_encounter_start(self.session)

        abort.assert_called_once_with(
            self.store, 19, 81, 3104, on_aborted=abort_room_encounter
        )
        runtime.release_groups.assert_called_once_with(state.generation)
        self.assertIsNone(state.group_lease)
        self.assertIsNone(state.fight)
        self.assertIsNone(state.pending_guardian_attack)
        self.assertFalse(self.base.call_queue())
        self.assertFalse(self.base.call_queue())
        self.base.character["x"] = state.character["x"] = 127
        self.assertTrue(self.base.call_queue())
        self.assertEqual(state.owned_story_ambush_admission["pose"]["x"], 127)

    def test_ticket_requires_exact_owner_pose_group_readiness_and_is_one_use(self):
        ticket = self._queue()
        self.assertEqual(ticket["owner"], 81)
        self.assertEqual(ticket["generation"], "generation-1")
        self.group["members"] = tuple(dict(row) for row in self.base.group_members)
        self.assertTrue(self._consume())
        self.assertIsNone(self.state.owned_story_ambush_admission)
        self.assertIsNone(self.state.connection.owned_story_auto_frontier)
        with self.assertRaisesRegex(ValueError, "issued native group"):
            self._consume()

        # An actual change to one tuple member still fails the durable list
        # comparison, even though list/tuple container shapes are compatible.
        self.state.pending_guardian_attack = None
        self.state.owned_story_ambush_admission = None
        self.state.body = b""
        self.group["members"] = tuple(dict(row) for row in self.base.group_members)
        self._queue()
        changed = [dict(row) for row in self.base.group_members]
        changed[1]["id"] -= 1
        self.group["members"] = tuple(changed)
        with self.assertRaisesRegex(ValueError, "issued native group"):
            self._consume()

        # Reissue a legitimate ticket for each adversarial mutation. A mismatch
        # must fail before the combat approach exception is waived.
        self.group["members"] = tuple(dict(row) for row in self.base.group_members)
        mutations = (
            lambda value: value.update(account_id=20),
            lambda value: value.update(generation="stale-generation"),
            lambda value: value.update(owner=82),
            lambda value: value.update(profile_sha256="0" * 64),
            lambda value: value["pose"].update(x=127),
            lambda value: value.update(attack_body=b"forged"),
            lambda value: value.update(room_order=2),
            lambda value: value.update(group_id=702),
            lambda value: value.update(ready_steps=("missing-step",)),
        )
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                self.state.pending_guardian_attack = None
                self.state.owned_story_ambush_admission = None
                self.state.body = b""
                self._queue()
                changed = deepcopy(self.state.owned_story_ambush_admission)
                mutate(changed)
                self.state.owned_story_ambush_admission = changed
                with self.assertRaises(ValueError):
                    self._consume()
                self.assertIsNone(self.state.owned_story_ambush_admission)

    def test_issue_rejects_unowned_or_forged_server_queue_body(self):
        self._queue()
        ticket = self.state.owned_story_ambush_admission
        self.state.owned_story_ambush_admission = None
        self.state.pending_guardian_attack = b"different"
        with self.assertRaisesRegex(ValueError, "authenticated selected session"):
            admission.issue(
                self.state,
                self.selected,
                owned_story_auto_start.requirements(self.selected, 1),
                self.group,
                ticket["attack_body"],
            )

    def test_rejected_genuine_ticket_clears_cached_frontier_for_a_fresh_room_check(
        self,
    ):
        self._queue()
        self.state.connection.owned_story_auto_frontier = (
            "huppermage-platform-1030",
            1,
            (1,),
        )
        # Keep the authentic one-use ticket but move away from its issued pose.
        self.state.character["x"] = 127
        with self.assertRaisesRegex(ValueError, "issued native group"):
            self._consume()
        self.assertIsNone(self.state.owned_story_ambush_admission)
        self.assertIsNone(self.state.connection.owned_story_auto_frontier)

    def test_public_or_unmarked_attack_keeps_the_normal_approach_path(self):
        # Public attacks are never eligible for this owner-only waiver.
        self.state.character["instance_id"] = 0
        self.state.owned_story_ambush_admission = None
        self.state.pending_guardian_attack = None
        self.assertFalse(admission.consume(self.session))
        self.state.character["instance_id"] = 501
        with patch(
            "wakfu_server.owned_story_controller.recognizes_instance",
            return_value=False,
        ):
            self.assertFalse(admission.consume(self.session))

        from wakfu_server.application.session_combat_admission import (
            CombatAdmissionMixin,
        )
        from wakfu_server.application.dispatch_result import DispatchResult

        class Harness(CombatAdmissionMixin):
            def __init__(self, state, runtime):
                self.state, self.runtime = state, runtime
                self.approach_calls = 0

            def approach_actor(self, *_args, **_kwargs):
                self.approach_calls += 1
                return True

        @contextmanager
        def lock():
            yield

        state = SimpleNamespace(
            loaded=True,
            rift_start_run=None,
            encounter_world_action=None,
            body=struct.pack(">qiihB", -99001, 124, -15, 0, 0),
            fight=None,
            bag_session=None,
            ranch_session=None,
            spectator_session=None,
            combat_session=None,
            group_lease=None,
            durable_fight_id=None,
            character=dict(self.base.character, instance_id=0),
            account_id=19,
            generation="generation-1",
            pending_guardian_attack=None,
            selected_group=None,
            connection=SimpleNamespace(owned_story_auto_frontier=None),
        )
        runtime = SimpleNamespace(
            PLANTINGS=SimpleNamespace(cancel=lambda *_args: None),
            HARVESTS=SimpleNamespace(cancel=lambda *_args, **_kwargs: None),
            COMBAT_GROUPS=SimpleNamespace(lock=lock()),
            combat_group_for_target=lambda *_args: self.group,
            COMBAT_TEST=False,
            DUNGEON_ROOM_RUNTIME_AVAILABLE=False,
            record=lambda **_kwargs: None,
            STORE=self.store,
        )
        harness = Harness(state, runtime)
        with patch(
            "wakfu_server.combat_geometry.published_geometry", return_value=object()
        ) as published, patch(
            "wakfu_server.actor_approach.combat_approach",
            return_value=(frozenset(), frozenset()),
        ), patch(
            "wakfu_server.owned_story_ambush_admission.consume", return_value=False
        ):
            result = harness.handle_encounter_start()
        self.assertEqual(result, DispatchResult.CONTINUE)
        published.assert_called_once_with(state.character["map_id"])
        self.assertEqual(harness.approach_calls, 1)

    def test_only_a_consumed_native_ticket_skips_the_ordinary_approach_branch(self):
        from wakfu_server.application.session_combat_admission import (
            CombatAdmissionMixin,
        )

        class AfterAdmission(BaseException):
            pass

        class Harness(CombatAdmissionMixin):
            def __init__(self, state, runtime):
                self.state, self.runtime = state, runtime
                self.approach_calls = 0

            def approach_actor(self, *_args, **_kwargs):
                self.approach_calls += 1
                return True

        @contextmanager
        def lock():
            yield

        state = SimpleNamespace(
            loaded=True,
            rift_start_run=None,
            encounter_world_action=None,
            body=b"",
            fight=None,
            bag_session=None,
            ranch_session=None,
            spectator_session=None,
            combat_session=None,
            group_lease=None,
            durable_fight_id=None,
            character=dict(self.base.character),
            account_id=19,
            generation="generation-1",
            pending_guardian_attack=None,
            selected_group=None,
            connection=SimpleNamespace(owned_story_auto_frontier=None),
        )
        runtime = SimpleNamespace(
            PLANTINGS=SimpleNamespace(cancel=lambda *_args: None),
            HARVESTS=SimpleNamespace(cancel=lambda *_args, **_kwargs: None),
            COMBAT_GROUPS=SimpleNamespace(lock=lock()),
            combat_group_for_target=lambda *_args: self.group,
            COMBAT_TEST=False,
            record=lambda **_kwargs: None,
            STORE=self.store,
        )
        harness = Harness(state, runtime)
        session = SimpleNamespace(state=state, runtime=runtime)
        with patch(
            "wakfu_server.dungeon_runtime_config.pinned_configuration",
            return_value=self.configuration,
        ):
            self.assertTrue(
                owned_story_auto_start.queue(
                    session, self.group, configuration=self.configuration
                )
            )
        state.body = state.pending_guardian_attack

        original_execute = self.base.db.execute

        def execute(query, params=None):
            if (
                "SELECT r.group_id,r.asset_map_id,r.room_order,g.members,g.status"
                in query
            ):
                return self.cursor_type(dict(self.base.durable_group, room_order=1))
            return original_execute(query, params)

        with patch.object(self.base.db, "execute", side_effect=execute), patch(
            "wakfu_server.owned_story_controller.recognizes_instance",
            return_value=True,
        ), patch(
            "wakfu_server.dungeon_runtime.configuration_for_instance",
            return_value=(None, self.configuration),
        ), patch(
            "wakfu_server.owned_story_controller._scope",
            return_value=(self.selected, {"platform-ready"}),
        ), patch(
            "wakfu_server.achievements.source_quest_encounters.candidate_monsters",
            side_effect=AfterAdmission,
        ):
            with self.assertRaises(AfterAdmission):
                harness.handle_encounter_start()
        self.assertIsNone(state.owned_story_ambush_admission)
        self.assertEqual(harness.approach_calls, 0)


if __name__ == "__main__":
    unittest.main()
