"""Connection-scoped locale and chat display settings from the native client."""

from types import SimpleNamespace
import unittest

from wakfu_server.application.dispatch_result import DispatchResult
from wakfu_server.application.session_languages import handle


class SessionLanguageTests(unittest.TestCase):
    def setUp(self):
        self.events = []
        # Valid notifications need neither SQL writes nor reply frames.
        self.session = SimpleNamespace(
            runtime=SimpleNamespace(record=lambda **row: self.events.append(row)),
            state=SimpleNamespace(
                loaded=False, character={"id": 1}, world_snapshot_pending=True
            ),
        )

    def receive(self, opcode, payload):
        self.session.state.opcode = opcode
        self.assertIs(handle(self.session, payload), DispatchResult.CONTINUE)

    def test_initial_and_postfight_notifications_are_independent_of_readiness(self):
        state = self.session.state
        for loaded in (False, True):
            state.loaded = loaded
            # Observed after 12925 and map changes. Spanish UI, English chat
            # display and community ES are three independent preferences.
            self.receive(13003, b"es")
            self.receive(12010, b"\x02\x04")
            self.assertEqual(state.client_locale, "es")
            self.assertEqual(state.chat_language_mask, 2)
            self.assertEqual(state.client_community, 4)
            self.assertIs(state.loaded, loaded)
            self.assertTrue(state.world_snapshot_pending)
        self.assertEqual(state.character, {"id": 1})
        state.character = {"id": 2}
        self.receive(13003, b"pt")
        self.assertEqual(state.client_locale, "pt")
        self.assertEqual(state.chat_language_mask, 2)
        self.assertEqual(state.client_community, 4)
        self.assertEqual(self.events, [])

    def test_all_native_bits_community_ids_and_empty_checkbox_selection(self):
        state = self.session.state
        for mask in range(16):
            for community in (*range(10), 11, 12, 13, 14, 255):
                self.receive(12010, bytes((mask, community)))
                self.assertEqual(state.chat_language_mask, mask)
                self.assertEqual(
                    state.client_community, -1 if community == 255 else community
                )
        for language in "fr en es pt de it nl ja ru ko ms tl".split():
            self.receive(13003, language.encode())
            self.assertEqual(state.client_locale, language)
        self.assertEqual(self.events, [])

    def test_malformed_notifications_do_not_overwrite_the_last_valid_pair(self):
        self.receive(13003, b"fr")
        self.receive(12010, b"\x05\x00")
        for opcode, invalid in (
            (13003, (b"", b"e", b"ES", b"zz", b"jp", b"es\0", b"\xff\xfe", b"\x02es")),
            (
                12010,
                (b"", b"\x02", b"\x02\x04\0", b"\x10\x04", b"\x01\x0a", b"\x01\xfe"),
            ),
        ):
            for body in invalid:
                with self.subTest(opcode=opcode, body=body):
                    self.receive(opcode, body)
                    self.assertEqual(len(self.events), 1)
                    event = self.events.pop()
                    self.assertEqual(event["event"], "request_rejected")
                    self.assertEqual(event["opcode"], opcode)
                    self.assertTrue(event["reason"])
                    state = self.session.state
                    self.assertEqual(state.client_locale, "fr")
                    self.assertEqual(state.chat_language_mask, 5)
                    self.assertEqual(state.client_community, 0)
        self.receive(12010, b"\x08\x06")
        self.assertEqual(state.chat_language_mask, 8)
        self.assertEqual(state.client_community, 6)
        self.assertEqual(self.events, [])
