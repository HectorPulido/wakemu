"""World advertisements pass through dispatch before the first map load."""

import struct
import sys
from threading import Lock
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from protocol_codec import decode_body
from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session import Session
from wakfu_server.combat_return_command import PendingEmergencyCommand
from wakfu_server.spatial_native import NativeSpatialError


FRAMES = (
    (649, 4, struct.pack(">i", 3), {"channel_id": 3}),
    (677, 4, struct.pack(">i", 3), {"channel_id": 3}),
    (1026, 6, b"", {}),
    (12225, 3, struct.pack(">q", 27), {"character_id": 27}),
    (13003, 3, b"es", {"language": "es"}),
    (12010, 3, b"\x05\x02", {"language_mask": 5, "community_id": 2}),
)


class SessionAnnouncementTests(unittest.TestCase):
    def setUp(self):
        self.connection = SimpleNamespace()
        self.runtime = Mock(LOCK=Lock(), LIVE={8: ("lease", self.connection)})
        self.approach = {"opcode": 13130}
        self.selection = object()
        self.session = Session.__new__(Session)
        self.session.runtime = self.runtime
        self.state = self.session.state = SimpleNamespace(
            connection=self.connection,
            service="world",
            selected=True,
            loaded=False,
            account_id=8,
            generation="lease",
            character={"id": 27, "account_id": 8},
            pending_actor_approach=self.approach,
            pending_mercenary_selection=self.selection,
            world_snapshot_pending=True,
            fight=None,
            combat_session=None,
            bag_session=None,
            pve_withdrawal_pending=None,
            pending_combat_return=None,
            pending_travel_resume=None,
            pending_return_command=PendingEmergencyCommand(),
        )

    def dispatch(self, opcode, route, body, *, prepare=False):
        self.state.opcode, self.state.route, self.state.body = opcode, route, body
        if prepare:
            self.assertIs(self.session.prepare_request(), DispatchResult.FALLTHROUGH)
        return self.session.dispatch_request()

    def test_selection_frames_preserve_pending_actions_until_map_ready(self):
        for opcode, route, payload, decoded in FRAMES:
            with self.subTest(opcode=opcode):
                self.assertEqual(decode_body("out", opcode, payload), decoded)
                self.state.opcode = opcode
                self.assertTrue(self.session.checkpoint_world_action())
                self.dispatch(opcode, route, payload, prepare=True)
                self.assertFalse(self.state.loaded)
                self.assertTrue(self.state.world_snapshot_pending)
                self.assertIs(self.state.pending_actor_approach, self.approach)
                self.assertIs(self.state.pending_mercenary_selection, self.selection)
        self.runtime.flush_positions.assert_not_called()
        self.runtime.record.assert_not_called()
        self.runtime.refresh_party.assert_not_called()
        self.assertEqual(self.connection.pending_party_bootstrap, (8, "lease", 27))
        self.assertEqual(
            self.runtime.CHANNELS.set_subscription.call_args_list,
            [call(8, "lease", 27, 3, enabled=enabled) for enabled in (True, False)],
        )
        self.runtime.send.assert_called_once_with(
            self.connection, "world", 12317, bytes(4)
        )
        self.assertEqual(self.state.client_locale, "es")
        self.assertEqual(
            (self.state.chat_language_mask, self.state.client_community), (5, 2)
        )

    def test_announcement_decoder_preserves_signed_community_locale_and_rewards_length(
        self,
    ):
        for community in (4, -1):
            self.assertEqual(
                decode_body("out", 12010, struct.pack(">Bb", 2, community)),
                {"language_mask": 2, "community_id": community},
            )
        # Decode the two wire bytes independently of the session's locale whitelist.
        self.assertEqual(decode_body("out", 13003, b"\xc3\xa9"), {"language": "é"})
        rewards = struct.pack(">i", 2) + b"\x08\x01"
        self.assertEqual(decode_body("in", 12317, bytes(4)), {"rewards_base64": ""})
        self.assertEqual(decode_body("in", 12317, rewards), {"rewards_base64": "CAE="})
        for direction, opcode, invalid in (
            ("out", 12010, (b"\x02", b"\x02\x04\x00")),
            ("out", 13003, (b"e", b"es\x00", b"\xc3\xff")),
            (
                "in",
                12317,
                (bytes(3), rewards[:-1], rewards + b"\x00", struct.pack(">i", -1)),
            ),
        ):
            for payload in invalid:
                with self.subTest(opcode=opcode, payload=payload), self.assertRaises(
                    ValueError
                ):
                    decode_body(direction, opcode, payload)

    def test_public_profile_queries_return_empty_without_reading_or_creating_profiles(
        self,
    ):
        self.state.loaded = True
        pending = self.state.pending_combat_return = dict(fight_id=77, held_requests=0)
        self.assertEqual(decode_body("in", 14159, b""), {"profile_present": False})
        for character_id in (0, 27, 28, (1 << 63) - 1):
            with self.subTest(character_id=character_id):
                body = struct.pack(">q", character_id)
                self.assertEqual(
                    decode_body("out", 14161, body), {"character_id": character_id}
                )
                self.runtime.reset_mock()
                self.dispatch(14161, 6, body, prepare=True)
                self.assertEqual(
                    self.runtime.mock_calls,
                    [call.send(self.connection, "world", 14159, b"")],
                )
                self.assertIs(self.state.pending_actor_approach, self.approach)
                self.assertIs(self.state.pending_mercenary_selection, self.selection)
                self.assertIs(self.state.pending_combat_return, pending)
                self.assertEqual(pending["held_requests"], 0)
                self.assertTrue(self.state.world_snapshot_pending)

    def test_public_profile_invalid_frames_and_stale_sessions_never_reply(self):
        body = struct.pack(">q", 27)
        self.assert_rejected(14161, 6, bytes(8), prepare=True)
        self.state.loaded = True
        for malformed in (b"", body[:-1], body + b"\x00"):
            with self.subTest(size=len(malformed)):
                with self.assertRaises(ValueError):
                    decode_body("out", 14161, malformed)
                self.assert_rejected(14161, 6, malformed, prepare=True)
        self.assert_rejected(14161, 6, struct.pack(">q", -1), prepare=True)
        self.assert_rejected(14161, 3, body, prepare=True)
        for field, value in (
            ("service", "dispatcher"),
            ("selected", False),
            ("character", None),
            ("character", {"id": 27, "account_id": 9}),
            ("generation", "stale"),
        ):
            with self.subTest(field=field), patch.object(self.state, field, value):
                self.assert_rejected(14161, 6, body)
        with patch.dict(self.runtime.LIVE, {8: ("lease", SimpleNamespace())}):
            self.assert_rejected(14161, 6, body, prepare=True)
        self.assertIs(self.state.pending_mercenary_selection, self.selection)

    def assert_loaded_announcements(self):
        self.state.loaded = True
        self.session.deliver_rift_transition = Mock()
        self.session.deliver_dungeon_transitions = Mock()
        self.session.refresh_shared_combat = Mock(return_value=False)
        self.session.attempt_shared_combat_attachment = Mock()
        self.session.command_recovery_holds_request = Mock(return_value=True)
        for opcode, route, payload, _ in FRAMES:
            with self.subTest(opcode=opcode):
                self.dispatch(opcode, route, payload, prepare=True)
        self.assertEqual(
            self.runtime.CHANNELS.set_subscription.call_args_list,
            [call(8, "lease", 27, 3, enabled=enabled) for enabled in (True, False)],
        )
        self.runtime.refresh_party.assert_called_once_with(
            "lease", self.state.character, recipient_only=True
        )
        self.runtime.send.assert_called_once_with(
            self.connection, "world", 12317, bytes(4)
        )
        self.assertEqual(self.state.client_locale, "es")
        self.assertEqual(
            (self.state.chat_language_mask, self.state.client_community), (5, 2)
        )
        self.assertIs(self.state.pending_actor_approach, self.approach)
        self.assertIs(self.state.pending_mercenary_selection, self.selection)
        self.assertTrue(self.state.world_snapshot_pending)
        self.runtime.flush_positions.assert_not_called()
        self.session.refresh_shared_combat.assert_not_called()
        self.session.attempt_shared_combat_attachment.assert_not_called()
        self.session.command_recovery_holds_request.assert_not_called()
        self.session.deliver_rift_transition.assert_not_called()
        self.session.deliver_dungeon_transitions.assert_not_called()

    def test_return_accepts_settings_and_still_holds_gameplay(self):
        pending = self.state.pending_combat_return = dict(fight_id=77, held_requests=0)
        self.assert_loaded_announcements()
        self.assertIs(self.state.pending_combat_return, pending)
        self.assertEqual(pending["held_requests"], 0)
        self.state.opcode, self.state.body = 13130, b""
        self.assertIs(self.session.prepare_request(), DispatchResult.CONTINUE)
        self.assertEqual(pending["held_requests"], 1)
        self.runtime.record.assert_called_with(
            event="combat_return_request_held",
            actor_id=27,
            fight_id=77,
            opcode=13130,
            held_requests=1,
        )

    def test_travel_resume_does_not_consume_announcements(self):
        pending = self.state.pending_travel_resume = dict(
            actor_id=27, action_id=14, held_requests=0
        )
        self.assert_loaded_announcements()
        self.assertIs(self.state.pending_travel_resume, pending)
        self.assertEqual(pending["held_requests"], 0)

    def test_announcements_do_not_enter_busy_shared_combat(self):
        self.state.fight = SimpleNamespace(id=77, phase="active")
        self.state.combat_session = object()
        self.assert_loaded_announcements()
        self.runtime.COMBAT_SESSIONS.lookup_character.assert_not_called()

    def assert_rejected(self, opcode, route, payload, *, prepare=False):
        self.runtime.record.reset_mock()
        self.dispatch(opcode, route, payload, prepare=prepare)
        self.runtime.record.assert_called_once()
        event = self.runtime.record.call_args.kwargs
        self.assertEqual(
            (event["event"], event["opcode"]), ("request_rejected", opcode)
        )
        self.runtime.send.assert_not_called()
        self.runtime.CHANNELS.set_subscription.assert_not_called()
        self.assertFalse(hasattr(self.connection, "pending_party_bootstrap"))
        self.assertFalse(hasattr(self.state, "client_locale"))
        self.assertFalse(hasattr(self.state, "chat_language_mask"))
        self.assertIs(self.state.pending_actor_approach, self.approach)

    def test_return_does_not_bypass_route_lease_or_character_validation(self):
        self.state.loaded = True
        pending = self.state.pending_combat_return = dict(fight_id=77, held_requests=0)
        for opcode, route, payload, _ in FRAMES:
            with self.subTest(opcode=opcode):
                self.assert_rejected(opcode, route + 1, payload, prepare=True)
                with patch.dict(self.runtime.LIVE, {8: ("lease", object())}):
                    self.assert_rejected(opcode, route, payload, prepare=True)
                for invalid in ({}, {"id": 0}, {"id": -27}, {"id": True}):
                    with patch.dict(
                        self.state.character, dict(account_id=8, **invalid), clear=True
                    ):
                        self.assert_rejected(opcode, route, payload, prepare=True)
        self.runtime.refresh_party.assert_not_called()
        self.assertEqual(pending["held_requests"], 0)

    def test_routes_ownership_and_replaced_connections_fail_before_handlers(self):
        for opcode, route, body, _ in FRAMES:
            with self.subTest(opcode=opcode):
                self.assert_rejected(opcode, route + 1, body)
                for field, invalid in (
                    ("service", "dispatcher"),
                    ("selected", False),
                    ("character", None),
                    ("character", SimpleNamespace(id=27, account_id=8)),
                    ("character", {"id": 27, "account_id": 9}),
                    ("generation", "stale"),
                    ("connection", SimpleNamespace()),
                ):
                    original = getattr(self.state, field)
                    setattr(self.state, field, invalid)
                    self.assert_rejected(opcode, route, body)
                    setattr(self.state, field, original)
                # True and 1 compare equal and resolve to the same live lease.
                with patch.dict(self.runtime.LIVE, {1: ("lease", self.connection)}):
                    for account, owner in ((True, 1), (1, True)):
                        with patch.object(
                            self.state, "account_id", account
                        ), patch.dict(self.state.character, account_id=owner):
                            self.assert_rejected(opcode, route, body)
        self.runtime.CHANNELS.clear_subscriptions.assert_not_called()
        self.assertFalse(getattr(self.state, "chat_pipes_active", False))

    def test_malformed_body_and_foreign_reward_id_do_not_publish(self):
        for opcode, route, body, _ in FRAMES:
            with self.subTest(opcode=opcode):
                self.assert_rejected(opcode, route, body + b"\x00")
        self.assert_rejected(12225, 3, struct.pack(">q", 28))

    def test_pending_inventory_correction_still_checkpoints_the_selected_lease(self):
        self.state.loaded = True
        self.state.pending_inventory_refresh = (8, "lease", 27)
        self.state.guild_chest_session = self.state.chest_opening = None
        self.state.flora_ticket = self.state.pending_artifact_action = None
        self.state.environment_ticket = self.state.environment_seat = None
        self.state.paid_container_ticket = None
        self.runtime.COMBAT_TEST = False
        self.session.deliver_rift_transition = Mock()
        self.session.deliver_dungeon_transitions = Mock(return_value=None)
        self.session.command_recovery_holds_request = Mock(return_value=False)
        self.session.restore_rejected_inventory_move = Mock()
        self.dispatch(12010, 3, b"\x05\x02", prepare=True)
        self.session.deliver_dungeon_transitions.assert_called_once_with(
            before_action=True
        )
        self.runtime.flush_positions.assert_called_once_with(
            account_id=8, generation="lease", character_id=27
        )
        self.session.restore_rejected_inventory_move.assert_called_once_with()
        self.assertEqual(self.state.chat_language_mask, 5)

    def test_selection_exit_clears_chat_before_a_new_character_can_subscribe(self):
        self.dispatch(*FRAMES[0][:3])
        self.state.body = b"\x00"
        self.runtime.HAVEN_BAG_EXTERIORS.discard.return_value = None
        self.session.cancel_character_operations = Mock()
        self.session.checkpoint_fight = Mock()
        # This selection owns no fight. Keep the unrelated health catalogue offline.
        health = SimpleNamespace(persist_aborted_fight=Mock())
        with patch.dict(sys.modules, {"wakfu_server.combat_health": health}):
            result = self.session.handle_character_selection_prepare()
        self.assertIs(result, DispatchResult.FALLTHROUGH)
        self.assertFalse(self.state.selected)
        self.assertIsNone(self.state.character)
        self.runtime.CHANNELS.clear_subscriptions.assert_called_once_with(8, "lease")
        self.assertFalse(self.state.chat_pipes_active)

    def test_disconnect_releases_only_old_lease_even_if_world_cleanup_fails(self):
        self.dispatch(*FRAMES[0][:3])
        self.runtime.LIVE[8] = ("new", SimpleNamespace())
        self.runtime.WORLD.deactivate_ecology.side_effect = NativeSpatialError(
            "invalid", "closed"
        )
        with self.assertRaisesRegex(NativeSpatialError, "closed"):
            self.session.close()
        self.runtime.CHANNELS.clear_subscriptions.assert_called_once_with(8, "lease")
        self.assertFalse(self.state.chat_pipes_active)
