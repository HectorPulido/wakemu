"""An in-flight native realm poll must not undo a successful handoff."""
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from protocol_codec import decode_body
from wakfu_server.application.session_protocol import ProtocolSessionMixin


class DispatcherRealmPollTests(unittest.TestCase):
    def setUp(self):
        self.session = ProtocolSessionMixin()
        self.session.state = SimpleNamespace(
            service="dispatcher", connection=object(), account_id=7, generation="first"
        )
        self.runtime = self.session.runtime = SimpleNamespace(
            STORE=SimpleNamespace(issue_token=Mock(return_value="opaque")),
            REALMS=b"realms",
            send=Mock(),
            record=Mock(),
            decode_body=decode_body,
            pack_text=lambda text: text.encode(),
        )
        for target, value in (
            ("server_identity.configured_server_name", "local"),
            ("server_identity.rename_realm", b"list"),
        ):
            stub = patch("wakfu_server." + target, return_value=value)
            stub.start()
            self.addCleanup(stub.stop)

    def request(self, opcode, now, *, route=8, realm=10):
        state = self.session.state
        state.route, state.opcode = route, opcode
        state.body = struct.pack(">iB", realm, 0) if opcode == 575 else b""
        with patch(
            "wakfu_server.application.session_protocol.time.monotonic", return_value=now
        ):
            self.session.handle_dispatcher()

    def sent(self):
        return [call.args[2] for call in self.runtime.send.call_args_list]

    def test_crossing_poll_is_one_shot_and_another_selection_can_retry(self):
        self.request(402, 0)
        self.request(402, 10)
        self.request(575, 20)
        self.request(402, 20.009)
        self.assertEqual(self.sent(), [453, 453, 466])
        self.runtime.record.assert_called_once_with(
            event="dispatcher_stale_realm_poll", opcode=402
        )
        self.request(402, 20.012)
        self.request(575, 21)
        self.request(575, 21.01)
        self.request(402, 22)
        self.assertEqual(self.sent(), [453, 453, 466, 453, 466, 466, 453])
        self.assertEqual(self.runtime.STORE.issue_token.call_count, 3)

    def test_first_list_reauthentication_other_routes_and_failed_selection(self):
        self.request(575, 1)
        self.request(402, 1.002)
        self.request(575, 2)
        self.session.state.generation = "second"
        self.request(402, 2.003)
        self.request(575, 3)
        self.request(402, 3.001, route=3)
        self.request(575, 4, route=3)
        self.request(402, 4.002)
        with self.assertRaisesRegex(ValueError, "Unknown local realm"):
            self.request(575, 5, realm=11)
        self.request(402, 5.002)
        self.assertEqual(self.sent(), [466, 453] * 4 + [453])
        self.runtime.record.assert_not_called()
        self.session.state.account_id = None
        with self.assertRaisesRegex(ValueError, "Authentication required"):
            self.request(402, 6)

    def test_failed_ticket_write_does_not_arm_poll_suppression(self):
        self.request(402, 1)
        self.runtime.send.side_effect = BrokenPipeError()
        with self.assertRaises(BrokenPipeError):
            self.request(575, 2)
        self.runtime.send.side_effect = None
        self.request(402, 2.002)
        self.assertEqual(self.sent(), [453, 466, 453])
        self.runtime.record.assert_not_called()
