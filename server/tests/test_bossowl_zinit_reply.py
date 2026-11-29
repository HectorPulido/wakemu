"""Bossowl keeps the native response available across objective settlement."""

import gzip
import json
from pathlib import Path
import struct
import unittest

from wakfu_server import npc_dialogue, quest_npc
from wakfu_server.dungeon_achievement_authority import queries_from_state


ROOT = Path(__file__).resolve().parents[2]


class BossowlZinitReplyTests(unittest.TestCase):
    def test_reply_after_credit_and_reopening(self):
        document = json.loads(
            Path(quest_npc.__file__)
            .with_name("native_quest_conversation_contracts.json")
            .read_text()
        )
        item = next(
            row for row in document["placements"] if row["row"]["reference_id"] == 1709
        )
        graph = {(node, choice): target for node, choice, target in item["graph"]}
        with gzip.open(
            ROOT / "database/protocol/npc-dialogues.json.gz", "rt"
        ) as source:
            native = json.load(source)
        nodes = {node["id"]: node for node in native["nodes"]}
        actor_id = item["row"]["actor_id"]
        state = dict(running=[2676], completed=[], objectives=[])
        player = dict(id=1, level=27)

        def available(choice):
            return quest_npc._criterion(
                None, player, choice["criteria"], queries_from_state(state)
            )

        session = npc_dialogue.DialogueSession(nodes, graph, authorize_choice=available)

        def reopen():
            node = quest_npc._running_root(None, player, item, state)
            return session.open(node, actor_id, lambda speaker, _: speaker == actor_id)

        self.assertEqual(reopen()[1], struct.pack(">ibq", 2437, 2, actor_id))
        request = dict(node_id=2437, choice_id=10322)
        offered = quest_npc._offered_mutation_choice(session, request)
        state["objectives"].append(8330)
        self.assertFalse(available(offered))
        self.assertEqual(
            quest_npc._choose_after_mutation(session, request, offered),
            (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 4131)),
        )
        self.assertEqual(reopen()[1], struct.pack(">ibq", 4131, 2, actor_id))
        self.assertEqual(
            session.choose(4131, 10318),
            (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 2437)),
        )
        self.assertEqual(
            session.choose(2437, 5911), (npc_dialogue.NODE_RESPONSE, b"\0" * 4)
        )
        state["objectives"].append(8335)
        self.assertEqual(reopen()[1], struct.pack(">ibq", 2437, 2, actor_id))
        state.update(running=[], completed=[2676], objectives=[8330])
        self.assertEqual(reopen()[1], struct.pack(">ibq", 2437, 2, actor_id))
