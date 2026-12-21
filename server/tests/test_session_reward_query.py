"""Protocol fixtures for csD (12225) and cAB (12317)."""

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session_reward_query import handle
from wakfu_server.application.world_publication import WorldPublication


class RewardQueryTests(unittest.TestCase):
    def setUp(self):
        self.body = bytes.fromhex("0102030405060708")
        self.state = SimpleNamespace(
            service="world",
            connection=object(),
            account_id=12,
            character={"id": 0x0102030405060708, "account_id": 12},
            loaded=False,
        )
        self.runtime = SimpleNamespace(send=Mock(), record=Mock())
        self.session = SimpleNamespace(state=self.state, runtime=self.runtime)

    def test_bootstrap_and_reopened_view_each_get_empty_rewards_protobuf(self):
        original = self.state.character.copy()
        for loaded in (False, True, True):
            self.state.loaded = loaded
            self.assertIs(handle(self.session, self.body), DispatchResult.FALLTHROUGH)
        self.assertEqual(
            self.runtime.send.call_args_list,
            [call(self.state.connection, "world", 12317, bytes(4))] * 3,
        )
        self.runtime.record.assert_not_called()
        self.assertEqual(self.state.character, original)

    def assert_rejected(self, body):
        self.runtime.record.reset_mock()
        self.assertIs(handle(self.session, body), DispatchResult.FALLTHROUGH)
        self.runtime.send.assert_not_called()
        self.runtime.record.assert_called_once()
        rejection = self.runtime.record.call_args.kwargs
        self.assertEqual(rejection["event"], "request_rejected")
        self.assertEqual(rejection["opcode"], 12225)
        self.assertTrue(rejection["reason"])

    def test_truncated_trailing_and_foreign_identifiers_are_rejected(self):
        for body in (
            b"",
            self.body[:-1],
            self.body + b"\0",
            self.body[::-1],
            bytes(8),
            b"\xff" * 8,
        ):
            with self.subTest(body=body):
                self.assert_rejected(body)

    def test_unowned_or_missing_character_is_rejected_even_with_matching_id(self):
        for owner in (13, None):
            with self.subTest(owner=owner):
                self.state.character["account_id"] = owner
                self.assert_rejected(self.body)
        self.state.character = None
        self.assert_rejected(self.body)

    def test_bootstrap_drops_reference_rewards_and_gifts_but_keeps_local_status(self):
        self.runtime.FRAMES = [
            {"direction": "in", "opcode": opcode, "body_base64": "AQ=="}
            for opcode in (12317, 13369, 12722)
        ]
        WorldPublication(self.runtime).replay(self.state.connection, 0, 3, 12)
        self.runtime.send.assert_called_once_with(
            self.state.connection, "world", 12722, b"\0"
        )
