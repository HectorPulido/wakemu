"""Route the native seat cancellation through the production request preprocessor."""

from contextlib import ExitStack
import struct
import unittest
from unittest.mock import Mock, patch

from test_application_session import session_fixture
from wakfu_server import environment_seats
from wakfu_server.application.dispatch_result import DispatchResult


class SeatStandRequestTests(unittest.TestCase):
    def session(self, body, *, seated=True):
        session = session_fixture(
            opcode=13429,
            body=body,
            selected=True,
            connection=object(),
            pending_combat_return=None,
            combat_session=None,
            pending_artifact_action=None,
            guild_chest_session=None,
            chest_opening=None,
            flora_ticket=None,
            environment_ticket=None,
            paid_container_ticket=None,
            world_snapshot_pending=False,
            environment_seat=dict(character_id=7, object_id=29267) if seated else None,
        )
        session.runtime.COMBAT_TEST = False
        session.runtime.STORE = object()
        session.runtime.send = Mock()
        session.committed_travel_holds_request = Mock(return_value=False)
        session.command_recovery_holds_request = Mock(return_value=False)
        session.deferred_native_combat_attachment = Mock(return_value=None)
        session.deliver_rift_transition = Mock()
        session.deliver_dungeon_transitions = Mock(return_value=None)
        session.checkpoint_world_action = Mock(return_value=True)
        return session

    def test_floor_click_and_explicit_stop_release_the_occupied_seat_once(self):
        for body in (bytes.fromhex("020010"), bytes.fromhex("030010")):
            with self.subTest(body=body), patch.object(
                environment_seats, "release"
            ) as release:
                session = self.session(body)
                session.publish_environment_scene = Mock()
                release.return_value = {"packets": [environment_seats.stop(7)]}
                self.assertIs(session.prepare_request(), DispatchResult.CONTINUE)
                self.assertIsNone(session.state.environment_seat)
                self.assertIs(session.prepare_request(), DispatchResult.FALLTHROUGH)
                release.assert_called_once_with(
                    session.runtime.STORE, 1, "selected-generation", 7
                )
                session.runtime.send.assert_called_once_with(
                    session.state.connection,
                    "world",
                    12088,
                    struct.pack(">Bhqi", 3, 16, 7, 0),
                )
                session.publish_environment_scene.assert_called_once_with(force=True)

    def test_failed_release_keeps_the_seat_until_a_successful_retry(self):
        session = self.session(bytes.fromhex("020010"))
        original = session.state.environment_seat
        session.state.character.update(map_id=1207, x=4, y=5, z=0)
        session.state.environment_scene_identity = None
        session.state.spectator_session = None
        session.runtime.world_static = Mock()
        free = environment_seats.occupancy(original["object_id"], 0)
        with ExitStack() as stack:
            stack.enter_context(
                patch(
                    "wakfu_server.world_scene_sync.nearby_object_ids",
                    return_value={original["object_id"]},
                )
            )
            stack.enter_context(
                patch(
                    "wakfu_server.application.environment_scene.overlay_ids",
                    return_value={},
                )
            )
            for module in (
                "environment_interactions",
                "environment_doors",
                "treasure_chests",
                "declared_treasure_rewards",
                "quest_chest_supplies",
                "paid_containers",
                "misty_sanctuary_barriers",
            ):
                stack.enter_context(
                    patch(f"wakfu_server.{module}.snapshots", return_value=())
                )
            snapshots = stack.enter_context(
                patch.object(environment_seats, "snapshots", return_value=[free])
            )
            release = stack.enter_context(patch.object(environment_seats, "release"))
            release.side_effect = [
                OSError("temporary disconnect"),
                {"packets": [environment_seats.stop(7)]},
            ]
            with self.assertRaisesRegex(OSError, "temporary disconnect"):
                session.prepare_request()
            self.assertIs(session.state.environment_seat, original)
            session.runtime.send.assert_not_called()
            snapshots.assert_not_called()
            self.assertIs(session.prepare_request(), DispatchResult.CONTINUE)
            self.assertIsNone(session.state.environment_seat)
            self.assertEqual(release.call_count, 2)
            self.assertEqual(
                [call.args[2:] for call in session.runtime.send.call_args_list],
                [environment_seats.stop(7), free],
            )

    def test_other_phases_malformed_frames_and_unseated_requests_never_release(self):
        for body, seated, expected in (
            ("010010", True, DispatchResult.CONTINUE),
            ("020011", True, DispatchResult.FALLTHROUGH),
            ("0200", True, DispatchResult.FALLTHROUGH),
            ("02001000", True, DispatchResult.FALLTHROUGH),
            ("020010", False, DispatchResult.FALLTHROUGH),
            ("030010", False, DispatchResult.FALLTHROUGH),
        ):
            with self.subTest(body=body, seated=seated):
                session = self.session(bytes.fromhex(body), seated=seated)
                original = session.state.environment_seat
                session.cancel_environment = Mock()
                self.assertIs(session.prepare_request(), expected)
                session.cancel_environment.assert_not_called()
                self.assertIs(session.state.environment_seat, original)
                session.runtime.send.assert_not_called()
