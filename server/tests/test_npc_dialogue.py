import struct
import unittest
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wakfu_server.npc_dialogue import (
    DialogueSession,
    UnavailableDialogueChoice,
    add_native_exits,
    decode_request,
)


class NpcDialogueTests(unittest.TestCase):
    def setUp(self):
        self.nodes = {
            1: {"id": 1, "criteria": "", "choices": [{"id": 5, "criteria": ""}]},
            2: {"id": 2, "criteria": "", "choices": []},
        }

    def test_native_open_and_choice_layout(self):
        session = DialogueSession(self.nodes, {(1, 5): 2})
        opcode, body = session.open(1, 100, lambda speaker, node: speaker == 100)
        self.assertEqual(opcode, 12969)
        self.assertEqual(
            decode_request(12535, body),
            {"node_id": 1, "speaker_type": 2, "speaker_id": 100},
        )
        self.assertEqual(session.choose(1, 5), (12218, struct.pack(">i", 2)))
        self.assertIsNone(session.choose(2, -1))
        self.assertIsNone(session.node_id)

    def test_rejects_spoofed_speaker_stale_and_unknown_choices(self):
        session = DialogueSession(self.nodes, {(1, 5): 2})
        with self.assertRaises(ValueError):
            session.open(1, 100, lambda *_: False)
        session.open(1, 100, lambda *_: True)
        for node, choice in [(2, 5), (1, 99), (1, -1)]:
            with self.assertRaises(ValueError):
                session.choose(node, choice)
        self.assertEqual(session.node_id, 1)

    def test_world_reply_closes_modal_after_speaker_leaves_range(self):
        from wakfu_server.application.session_objectives import ObjectivesSessionMixin
        from wakfu_server.rii_ecosystem_dialogue import SPEAKER

        events = []

        @contextmanager
        def transaction():
            try:
                yield Mock()
            except ValueError:
                events.append("rollback")
                raise

        app = ObjectivesSessionMixin()
        app.state = SimpleNamespace(
            opcode=12058,
            body=struct.pack(">ii", 1, 99),
            connection=object(),
            service=object(),
            account_id=7,
            generation="current",
            character={"id": 8, "account_id": 7, "map_id": 1385, "instance_id": 0},
            fight=None,
            spectator_session=None,
            bag_session=None,
        )
        app.runtime = SimpleNamespace(
            STORE=SimpleNamespace(connection=transaction, lock_character=Mock()),
            POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
            flush_positions=Mock(),
            record=Mock(),
            send=Mock(
                side_effect=lambda _connection, _service, op, _: events.append(op)
            ),
        )
        app.publish_settled_quest_packets = Mock()
        dialogue = DialogueSession(self.nodes, {(1, 5): 2})
        in_range = True
        dialogue.open(1, SPEAKER, lambda *_: in_range)
        app.state.npc_dialogue_session = dialogue
        with patch(
            "wakfu_server.achievements.mission_toolkit.settle", return_value=[]
        ) as settle:
            app.handle_world_dialogue()
            self.assertIs(app.state.npc_dialogue_session, dialogue)
            self.assertNotIn(12218, events)
            settle.assert_not_called()

            in_range = False
            app.state.body = struct.pack(">ii", 1, 5)
            events.clear()
            app.handle_world_dialogue()
            self.assertEqual(events[:2], ["rollback", 12218])
            app.runtime.send.assert_any_call(
                app.state.connection, app.state.service, 12218, bytes(4)
            )
            self.assertIsNone(app.state.npc_dialogue_session)
            self.assertIsNone(dialogue.node_id)
            settle.assert_not_called()

            in_range = True
            dialogue.open(1, SPEAKER, lambda *_: in_range)
            app.state.npc_dialogue_session = dialogue
            app.handle_world_dialogue()
            app.runtime.send.assert_called_with(
                app.state.connection, app.state.service, 12218, struct.pack(">i", 2)
            )
            settle.assert_called_once()

    def test_never_infers_native_graph_or_ignores_criteria(self):
        session = DialogueSession(self.nodes)
        session.open(1, 100, lambda *_: True)
        with self.assertRaises(UnavailableDialogueChoice):
            session.choose(1, 5)
        self.assertEqual(session.node_id, 1)
        self.nodes[2]["criteria"] = "SERVER_QUEST_FLAG"
        session.graph[(1, 5)] = 2
        with self.assertRaises(ValueError):
            session.choose(1, 5)
        self.assertEqual(session.node_id, 1)

    def test_add_native_exits_only_for_unconditional_choices_in_allowed_nodes(self):
        self.nodes[1]["choices"] = [
            {"id": 5, "type": 10, "criteria": ""},
            {"id": 6, "type": 10, "criteria": "SERVER_QUEST_FLAG"},
            {"id": 7, "type": 7, "criteria": ""},
        ]
        self.nodes[2]["choices"] = [{"id": 8, "type": 10, "criteria": ""}]
        graph = {}
        add_native_exits(graph, self.nodes, {1})
        self.assertEqual(graph, {(1, 5): 0})

    def test_rejects_malformed_requests(self):
        for opcode, body in [(12535, b""), (12058, bytes(9)), (0, bytes(8))]:
            with self.assertRaises(ValueError):
                decode_request(opcode, body)

    def test_duplicate_choice_on_new_node_is_ignored_without_masking_current_choices(
        self,
    ):
        self.nodes[2]["choices"] = [{"id": 6, "criteria": ""}]
        session = DialogueSession(self.nodes, {(1, 5): 2, (2, 6): 1})
        session.open(1, 100, lambda *_: True)
        session.choose(1, 5)
        self.assertIsNone(session.choose(2, 5))
        self.assertEqual(session.node_id, 2)
        with self.assertRaises(ValueError):
            session.choose(2, 99)
        self.assertEqual(session.choose(2, 6), (12218, struct.pack(">i", 1)))
        self.assertEqual(session.choose(1, 5), (12218, struct.pack(">i", 2)))
