"""The native Adventures command points to browser sign-in without an embed."""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session_objectives import ObjectivesSessionMixin
from wakfu_server.application.session_social import SocialSessionMixin
from wakfu_server.ecology_feedback import information


class ChatSession(SocialSessionMixin, ObjectivesSessionMixin):
    pass


class AdventuresChatTests(unittest.TestCase):
    def test_chat_returns_public_browser_instructions_without_issuing_tokens(self):
        session = ChatSession()
        session.runtime = Mock()
        session.state = SimpleNamespace(
            connection=object(),
            service="World",
            opcode=0,
            body=b"",
            account_id=3,
            character={"id": 7},
            loaded=True,
            fight=None,
            combat_session=None,
            hero_switch_pending=None,
            spectator_session=None,
        )
        address = "https://game.example/adventures/player/"
        for command, url, expected in (
            (
                "!Adventures",
                address,
                f"Open {address} in your browser and sign in with your Wakemu account.",
            ),
            ("!adventures other", address, "Usage: !adventures"),
            (
                "!adventures",
                address + "#token=private",
                "Invalid objectives player URL",
            ),
            (
                "!adventures",
                address + "?token=private",
                "Invalid objectives player URL",
            ),
            (
                "!adventures",
                "https://user:pw@game.example/player/",
                "Invalid objectives player URL",
            ),
        ):
            with self.subTest(command=command, url=url), patch.dict(
                os.environ,
                WAKFU_OBJECTIVES_MODE="external",
                WAKFU_OBJECTIVES_PUBLIC_URL=url,
            ), patch("wakfu_server.command_permissions.authorize_command") as authorize:
                session.runtime.reset_mock()
                session.runtime.decode_body.return_value = {"text": command}
                self.assertEqual(session.handle_local_chat(), DispatchResult.CONTINUE)
                authorize.assert_called_once_with(session.runtime.STORE, 3, command)
                session.runtime.STORE.connection.assert_not_called()
                session.runtime.send.assert_called_once_with(
                    session.state.connection,
                    session.state.service,
                    *information(expected),
                )
