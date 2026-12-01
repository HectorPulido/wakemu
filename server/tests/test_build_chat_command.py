import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from wakfu_server.application.session_social import SocialSessionMixin
from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.wire import proto_field


class BuildChatCommandTest(unittest.TestCase):
    def setUp(self):
        self.session = SocialSessionMixin()
        self.character = dict(
            id=23,
            level=96,
            builds={
                1: {"sheet": proto_field(24, 65).hex()},
                127: {"sheet": proto_field(24, 95).hex()},
            },
            dungeon_modulation={"automatic": True, "build_index": 127},
            active_build_index=127,
        )
        self.session.state = SimpleNamespace(
            character=self.character,
            connection="conn",
            service="world",
            opcode=0,
            body=b"",
        )
        self.session.runtime = Mock()
        self.session.activate_owned_build = Mock(return_value=self.character)

    def chat(self, text):
        self.session.runtime.decode_body.return_value = {"text": text}
        self.assertEqual(self.session.handle_local_chat(), DispatchResult.CONTINUE)
        connection, service, opcode, payload = self.session.runtime.send.call_args.args
        self.assertEqual((connection, service, opcode), ("conn", "world", 349))
        return payload[4:].decode()

    def test_list_and_return_to_projected_owned_build(self):
        listing = self.chat("!build")
        self.assertIn("0 (level 96)", listing)
        self.assertIn("1 (level 65)", listing)
        self.assertNotIn("127", listing)
        self.session.activate_owned_build.assert_not_called()
        self.assertIn("Effective level: 95", self.chat("!BUILD 0"))
        self.session.activate_owned_build.assert_called_once_with(23, 0)

    def test_invalid_index_and_store_refusal(self):
        for command in ("!build 128", "!build -1", "!build 0 1", "!build １２"):
            self.assertIn("Use !build", self.chat(command))
        self.session.activate_owned_build.assert_not_called()
        self.session.activate_owned_build.side_effect = ValueError("In combat")
        self.assertIn("In combat", self.chat("!build 1"))
        self.session.activate_owned_build.assert_called_once_with(23, 1)
