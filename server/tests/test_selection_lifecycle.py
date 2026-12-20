"""Exercise actual selector, idle, world bootstrap and first input dispatch."""

from time import monotonic
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch

from wakfu_server import intro_cinematic
from wakfu_server.application.session import Session
from wakfu_server.application.dispatch_result import DispatchResult


class SelectionLifecycleTests(unittest.TestCase):
    def make_session(self):
        runtime = MagicMock()
        runtime.STOPPING.is_set.return_value = False
        runtime.STORE.session_health.return_value = {
            "valid": True,
            "renewed_until": 9999999999,
        }
        runtime.CHECKPOINT_WRITER.observe_database_health.return_value = {
            "resumed": False
        }
        runtime.HAVEN_BAG_EXTERIORS.discard.return_value = None
        runtime.COMBAT_SESSIONS.lookup_character.return_value = None
        runtime.COMBAT_SESSIONS.registry.lease_generation_active.return_value = False
        runtime.DUNGEON_TRANSITION_OUTBOX_AVAILABLE = False
        runtime.COMBAT_TEST = True
        session = Session(runtime, None, None, "world", None)
        state = session.state
        state.connection = SimpleNamespace(ranch_scene_refresh=None)
        state.account_id, state.generation = 1, "current"
        state.selected = True
        state.character = dict(
            id=10, account_id=1, map_id=1134, instance_id=0, hp=60, max_hp=60
        )
        return session

    def test_selector_retires_character_timers_before_the_next_idle_poll(self):
        session = self.make_session()
        state = session.state
        state.loaded = True
        state.opcode, state.body = 13488, b"\x00"
        state.character.update(
            map_id=1465, instance_id=intro_cinematic.private_instance_id(10)
        )
        scene = intro_cinematic.IntroCinematic(intro_cinematic.ogrest_actor(10)[0])
        scene.start(monotonic())
        state.intro_cinematic_scene = scene
        state.quest_source_ticket = {"token": "old", "due_ms": 0}
        state.quest_source_opening_ack = "old"
        state.quest_source_poll_after = 0
        state.pending_rii_lesson_guide = (10, 12)
        state.flora_retry_body = b"old"
        self.assertIs(session.prepare_request(), DispatchResult.FALLTHROUGH)
        self.assertIs(session.dispatch_request(), DispatchResult.FALLTHROUGH)
        scene.deadline = monotonic() - 1
        self.assertTrue(session.poll_idle_before_input())
        self.assertIsNone(state.character)
        self.assertFalse(state.selected or state.loaded)
        self.assertIsNone(state.intro_cinematic_scene)
        self.assertIsNone(state.quest_source_ticket)
        self.assertIsNone(state.quest_source_opening_ack)
        self.assertIsNone(state.pending_rii_lesson_guide)
        self.assertIsNone(state.flora_retry_body)
        session.runtime.HARVESTS.cancel.assert_called_once_with(
            10, generation="current"
        )
        session.runtime.PLANTINGS.cancel.assert_called_once_with(10, "current")
        session.runtime.STORE.clear_character.assert_called_once_with(1, "current")

    def test_map_ready_retries_before_one_scene_dispatch_or_stops_if_still_busy(self):
        from wakfu_server.position_buffer import PositionOwnerBusy

        for busy in (False, True):
            with self.subTest(still_busy=busy):
                session = self.make_session()
                runtime = session.runtime
                runtime.COMBAT_TEST = False
                session.state.loaded = True
                session.state.opcode, session.state.body = 14689, b""
                session.deliver_rift_transition = Mock()
                session.deliver_dungeon_transitions = Mock(return_value=None)
                session.sync_loaded_world_snapshot = Mock(return_value=True)
                runtime.flush_positions.side_effect = [
                    PositionOwnerBusy(),
                    PositionOwnerBusy() if busy else 0,
                ]
                result = session.prepare_request()
                scope = call(account_id=1, generation="current", character_id=10)
                self.assertEqual(runtime.flush_positions.call_args_list, [scope, scope])
                runtime.POSITIONS.account_barrier.assert_called_once_with(
                    1, timeout=0.15
                )
                session.sync_loaded_world_snapshot.assert_not_called()
                if busy:
                    self.assertIs(result, DispatchResult.CONTINUE)
                    runtime.record.assert_called_once_with(
                        event="request_position_busy", actor_id=10, opcode=14689
                    )
                    runtime.send.assert_called_once()
                else:
                    self.assertIs(result, DispatchResult.FALLTHROUGH)
                    self.assertIs(
                        session.dispatch_request(), DispatchResult.FALLTHROUGH
                    )
                    session.sync_loaded_world_snapshot.assert_called_once_with(
                        force=True
                    )
                    runtime.record.assert_called_once_with(
                        event="transport_objects_initialized", actor_id=10, map_id=1134
                    )
                    runtime.send.assert_not_called()

    def test_invalid_selector_retains_current_operations(self):
        session = self.make_session()
        state = session.state
        state.loaded = True
        state.opcode, state.body = 13488, b""
        ticket = state.quest_source_ticket = {"token": "live"}
        with self.assertRaisesRegex(ValueError, "Invalid character selection"):
            session.dispatch_request()
        self.assertIs(state.quest_source_ticket, ticket)
        session.runtime.STORE.clear_character.assert_not_called()

    @patch("wakfu_server.application.mission_character_dispatch.ready")
    @patch("wakfu_server.haven_world_travel.pending", return_value=None)
    @patch("wakfu_server.item_teleports.pending", return_value=None)
    @patch("wakfu_server.astrub_arrival_scene.recover_login", return_value=None)
    def test_cached_first_input_joins_once_and_dispatches_the_original_action(self, *_):
        for opcode, handler in (
            (12767, "handle_inventory_move"),
            (12804, "handle_equipment_action"),
            (12995, "handle_resource_collect"),
            (13130, "handle_encounter_start"),
            (13241, "handle_fight_join"),
            (12058, "handle_world_dialogue"),
        ):
            with self.subTest(opcode=opcode):
                session = self.make_session()
                state = session.state
                state.opcode, state.body = opcode, b"first"
                session.runtime.transports.for_map.return_value = None
                session.publish_account_item_spells = Mock()
                session.deliver_rift_transition = Mock()
                session.deliver_dungeon_transitions = Mock(return_value=None)
                session.resume_settled_shared_combat = Mock()
                session.publish_custom_task_cards = Mock()
                session.mark_static_sync_pending = Mock()
                session.attempt_shared_combat_attachment = Mock()
                action = Mock(return_value=DispatchResult.FALLTHROUGH)
                setattr(session, handler, action)
                self.assertIs(session.prepare_request(), DispatchResult.FALLTHROUGH)
                self.assertTrue(state.loaded)
                self.assertIs(session.dispatch_request(), DispatchResult.FALLTHROUGH)
                action.assert_called_once_with()
                self.assertEqual((state.opcode, state.body), (opcode, b"first"))
                state.opcode = 14689
                self.assertIs(session.prepare_request(), DispatchResult.FALLTHROUGH)
                session.runtime.join_world.assert_called_once()
