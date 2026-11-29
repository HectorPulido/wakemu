"""Wikan's debrief remains readable after the reserve quest retains Active."""

import gzip
import json
from pathlib import Path
import struct
import unittest
from unittest.mock import MagicMock, patch

from wakfu_server import npc_dialogue, quest_npc
from wakfu_server.dungeon_achievement_authority import queries_from_state


ROOT = Path(__file__).resolve().parents[2]


class WikanQuestReplyTests(unittest.TestCase):
    def test_finish_dialogue_with_completed_predecessor_still_active(self):
        document = json.loads(
            Path(quest_npc.__file__)
            .with_name("native_quest_conversation_contracts.json")
            .read_text()
        )
        item = next(
            row for row in document["placements"] if row["row"]["reference_id"] == 3272
        )
        row = item["row"]
        definitions, bindings = quest_npc.conversation.validate_rules(document)
        publication = document, definitions, bindings
        visible = dict(row, _quest_publication=publication)
        with gzip.open(
            ROOT / "database/protocol/npc-dialogues.json.gz", "rt"
        ) as source:
            native = json.load(source)
        nodes = {node["id"]: node for node in native["nodes"]}
        state = dict(
            running=[2159],
            completed=[2158],
            objectives=[4274, 4275],
            active=[2158, 2159],
        )
        player = dict(
            id=7,
            account_id=1,
            map_id=527,
            instance_id=0,
            **item["interaction_anchor"],
        )
        store = MagicMock()
        store.character.return_value = player

        with (
            patch.object(quest_npc, "publication", return_value=publication),
            patch.object(quest_npc, "_owner"),
            patch.object(quest_npc, "_row", return_value=(visible, item)),
            patch.object(quest_npc, "_activate", return_value=[]),
            patch.object(quest_npc, "_nearby_placement", return_value=True),
            patch.object(
                quest_npc, "queries", side_effect=lambda *_: queries_from_state(state)
            ),
            patch.object(npc_dialogue, "catalog", return_value={"node_index": nodes}),
        ):
            session, packets = quest_npc.begin(
                store,
                1,
                "lease",
                player,
                row["actor_id"],
                594,
                character_provider=lambda: player,
                rows_provider=lambda: [visible],
            )
            self.assertEqual(
                packets,
                [
                    (
                        npc_dialogue.OPEN_RESPONSE,
                        struct.pack(">ibq", 2814, 2, row["actor_id"]),
                    )
                ],
            )
            self.assertFalse(session.authorize_node(nodes[7143]))
            self.assertFalse(
                quest_npc._criterion(
                    store, player, nodes[7144]["criteria"], queries_from_state(state)
                )
            )
            self.assertTrue(session.authorize_node(nodes[7144]))
            request = dict(node_id=2814, choice_id=15250)
            offered = quest_npc._offered_mutation_choice(session, request)

            state.update(
                running=[], completed=[2158, 2159], objectives=[4274, 4275, 4278]
            )
            self.assertEqual(
                quest_npc._choose_after_mutation(session, request, offered),
                (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 7144)),
            )
            self.assertEqual(
                session.choose(7144, 15251),
                (npc_dialogue.NODE_RESPONSE, b"\0" * 4),
            )
            state["objectives"].remove(4278)
            self.assertFalse(session.authorize_node(nodes[7144]))
