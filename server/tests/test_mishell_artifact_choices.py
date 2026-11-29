"""Mishell's original quest replies require the earned account artifact."""

from contextlib import nullcontext
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from wakfu_server import quest_npc
from wakfu_server.dungeon_achievement_authority import queries_from_state

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/maps/native_quest_conversation_contracts.json"
)
CASES = (
    (-2251799934993220, 834, 3277, 21598, (3802, 9683), (3825, 9684)),
    (-2251799934994305, 848, 3229, 21599, (3845, 9723), (3846, 9724)),
)


class MishellActualArtifactTests(unittest.TestCase):
    def test_both_original_replies_require_earned_inventory_and_keep_the_item(self):
        document = json.loads(SOURCE.read_bytes())
        for actor, action, quest, reference, first, terminal in CASES:
            with self.subTest(quest=quest):
                (placement,) = [
                    item
                    for item in document["placements"]
                    if item["row"]["actor_id"] == actor
                ]
                row = placement["row"]
                state = dict(
                    running=[quest], active=[quest], completed=[], objectives=[]
                )
                owner = dict(
                    id=7,
                    account_id=9,
                    account_quest_items=[],
                    quest_items=[],
                    inventory_items=[],
                    exploration_secrets={"account_item_refs": (reference,)},
                )
                store = Mock()
                store.connection.return_value = nullcontext(Mock())
                store.character.return_value = owner

                def begin():
                    session, _ = quest_npc.begin(
                        store,
                        owner["account_id"],
                        "lease",
                        owner,
                        actor,
                        action,
                        character_provider=lambda: owner,
                        rows_provider=lambda: [row],
                    )
                    return session

                with (
                    patch.object(
                        quest_npc, "publication", return_value=(document, {}, {})
                    ),
                    patch.object(quest_npc, "_row", return_value=(row, placement)),
                    patch.object(quest_npc, "_owner"),
                    patch.object(quest_npc, "_nearby_placement", return_value=True),
                    patch.object(quest_npc, "qualified_placement", return_value=True),
                    patch.object(
                        quest_npc, "queries", return_value=queries_from_state(state)
                    ),
                    patch(
                        "wakfu_server.achievements.storage.load_locked",
                        return_value=state,
                    ),
                ):
                    session = begin()
                    with self.assertRaisesRegex(ValueError, "not offered"):
                        session.choose(*first)
                    owner["account_quest_items"] = [
                        dict(
                            account_id=owner["account_id"],
                            reference=reference,
                            quantity=1,
                        )
                    ]
                    session = begin()
                    session.choose(*first)
                    selected = quest_npc._offered_mutation_choice(
                        session, dict(node_id=terminal[0], choice_id=terminal[1])
                    )
                    self.assertEqual(selected["id"], terminal[1])
                    session.choose(*terminal)
                    self.assertIsNone(session.node_id)
                    self.assertEqual(owner["account_quest_items"][0]["quantity"], 1)
