"""Strict installed-calendar and real isolated inventory tests for Al Howin."""

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
import unittest

from postgres_case import PostgresCase
from wakfu_server import npc_dialogue, quest_inventory
from wakfu_server.achievements import conversation, halouine_missions as event, storage
from wakfu_server.dungeon_entry_payment import InsufficientEntranceItems


DEFINITIONS = {
    int(quest): row
    for quest, row in json.loads(
        Path(__file__)
        .with_name("fixtures")
        .joinpath("halouine_native_conversation_definitions.json")
        .read_bytes()
    ).items()
}
START = datetime(2026, 10, 16, 10, tzinfo=timezone.utc).timestamp()
END = datetime(2026, 11, 3, 10, tzinfo=timezone.utc).timestamp()
INTRO = (2073, 239, 1930, 4147)
WOOL_ACCEPT = (2756, 417, 2286, 5500)
WOOL_DELIVER = (2756, 417, 2284, 5490)
SKULL_ACCEPT = (2756, 417, 2285, 5499)
SKULL_DELIVER = (2756, 417, 2284, 5489)
SOUL_ACCEPT = (2756, 417, 4406, 10797)
SOUL_DELIVER = (2756, 417, 2284, 10798)


class HalouineSourceTests(unittest.TestCase):
    def test_exact_edges_and_strict_calendar(self):
        native_path = (
            Path(__file__).resolve().parents[2]
            / "database/protocol/npc-dialogues.json.gz"
        )
        native = json.loads(gzip.decompress(native_path.read_bytes()))
        speakers = {row["ref"]: row for row in native["speakers"]}
        nodes = {row["id"]: row for row in native["nodes"]}
        for (reference, action, node, choice), edge in event.EDGES.items():
            with self.subTest(quest=edge.quest, node=node, choice=choice):
                self.assertIn(
                    action, [row["id"] for row in speakers[reference]["actions"]]
                )
                offered = next(
                    row for row in nodes[node]["choices"] if row["id"] == choice
                )
                for item in edge.payment:
                    self.assertIn(
                        f"GetItemQuantity({item.reference})>={item.quantity}",
                        offered["criteria"].replace(" ", ""),
                    )
                definition = DEFINITIONS[edge.quest]
                self.assertEqual(
                    conversation._digest(definition),
                    event.DEFINITION_HASHES[edge.quest],
                )
                self.assertEqual(definition["cjI"], event.WINDOW)
                self.assertIn(edge.objective, [row["d"] for row in definition["cjJ"]])
        owner = {"level": 10, "map_id": 527, "instance_id": 0}
        state = {"completed": [], "running": []}
        for time, expected in (
            (START - 0.001, None),
            (START, None),
            (START + 0.001, 0),
            (END - 0.001, 0),
            (END, None),
            (END + 0.001, None),
        ):
            self.assertEqual(
                event.offer_cycle(None, owner, state, INTRO, now_ms=round(time * 1000)),
                expected,
            )
        active_time = round((START + 1) * 1000)
        for disallowed in (dict(owner, level=9), dict(owner, instance_id=1)):
            self.assertIsNone(
                event.offer_cycle(None, disallowed, state, INTRO, now_ms=active_time)
            )


class HalouineSettlementTests(PostgresCase):
    def test_intro_and_repeated_turnins_use_owner_inventory_and_settle_once(self):
        account = self.store.register("halouine-owner", "isolated-password")["id"]
        owner = self.store.create_character(account, "Season Hunter")["id"]
        self.store.clock = lambda: START + 60
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET level=10,map_id=527,x=-86,y=-50,z=4 WHERE id=%s",
                (owner,),
            )

        def apply(identity, cycle=0, *, clock=None, wrong_placement=False):
            reference, action, node, choice = identity
            edge = event.EDGES[identity]
            actor = -2251799934990000 - reference
            speaker = dict(
                actor_id=actor,
                reference_id=reference,
                map_id=527,
                instance_id=0,
                x=-86,
                y=-50,
                z=4,
                direction=0,
                dialogue_root=node,
                action_ids=[action],
                interaction_range=3,
                enabled=True,
            )
            nodes = npc_dialogue.catalog()["node_index"]
            session = npc_dialogue.DialogueSession(
                nodes,
                {(node, choice): 0},
                authorize_choice=lambda offered: offered["id"] == choice,
            )
            session.open(
                node,
                actor,
                lambda speaker_id, node_id: (speaker_id, node_id) == (actor, node),
            )
            digest = conversation.placement_signature(speaker)
            if wrong_placement:
                speaker["z"] = 5
            self.store.clock = lambda: START + 60 if clock is None else clock
            with self.store.connection() as db:
                current = self.store.character(account, owner, db)
                return event.settle(
                    db,
                    self.store,
                    current,
                    session,
                    DEFINITIONS[edge.quest],
                    speaker,
                    placement_sha256=digest,
                    action_id=action,
                    node_id=node,
                    choice_id=choice,
                    offered_cycle=cycle,
                )

        def supply(reference, quantity, slot):
            with self.store.connection() as db:
                if reference in quest_inventory.REFERENCES:
                    db.execute(
                        "INSERT INTO character_quest_items(character_id,reference,quantity) VALUES (%s,%s,%s)",
                        (owner, reference, quantity),
                    )
                else:
                    bag = db.execute(
                        "SELECT uid FROM inventory_containers WHERE character_id=%s AND kind=0 ORDER BY uid LIMIT 1",
                        (owner,),
                    ).fetchone()["uid"]
                    db.execute(
                        "INSERT INTO inventory_items(character_id,reference,quantity,container,slot) VALUES (%s,%s,%s,%s,%s)",
                        (owner, reference, quantity, bag, slot),
                    )

        def quantities(references):
            with self.store.connection() as db:
                return {
                    reference: db.execute(
                        "SELECT COALESCE(SUM(quantity),0) AS amount FROM "
                        "(SELECT quantity FROM inventory_items WHERE character_id=%s AND reference=%s UNION ALL "
                        "SELECT quantity FROM character_quest_items WHERE character_id=%s AND reference=%s) owned",
                        (owner, reference, owner, reference),
                    ).fetchone()["amount"]
                    for reference in references
                }

        for invalid in (START, END):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                apply(INTRO, clock=invalid)
        with self.assertRaisesRegex(ValueError, "Unqualified"):
            apply(INTRO, wrong_placement=True)
        intro = apply(INTRO)
        self.assertEqual(intro["completed"], [631])
        self.assertEqual(intro["new_objectives"], [1373])
        codes = [code for code, _ in intro["packets"]]
        self.assertLess(codes.index(13312), codes.index(13832))
        self.assertFalse(apply(INTRO)["applied"])
        self.assertTrue(apply(WOOL_ACCEPT)["applied"])
        supply(17690, 4, 20)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            apply(WOOL_DELIVER, clock=END)
        self.assertEqual(quantities([17690]), {17690: 4})
        self.assertEqual(apply(WOOL_DELIVER)["completed"], [1579])
        self.assertFalse(apply(WOOL_DELIVER)["applied"])
        self.assertEqual(quantities([17690]), {17690: 1})

        self.assertTrue(apply(SKULL_ACCEPT)["applied"])
        supply(17689, 10, 21)
        supply(17695, 10, 22)
        with self.assertRaises(InsufficientEntranceItems):
            apply(SKULL_DELIVER)
        self.assertEqual(
            quantities([17689, 17695, 17696]), {17689: 10, 17695: 10, 17696: 0}
        )
        supply(17696, 10, 23)
        self.assertEqual(apply(SKULL_DELIVER)["completed"], [1581])

        with self.assertRaisesRegex(ValueError, "unavailable"):
            apply(SOUL_ACCEPT)
        # The preceding 4289 producer belongs to another batch. Isolated
        # settlement tests start this case with its earned journal projection.
        with self.store.connection() as db:
            current = storage.load_locked(db, owner)
            current["completed"].append(4289)
            storage.store(db, owner, current)
        supply(26349, 13, 24)
        self.assertTrue(apply(SOUL_ACCEPT)["applied"])
        self.assertFalse(apply(SOUL_ACCEPT)["applied"])
        self.assertEqual(apply(SOUL_DELIVER)["completed"], [4290])
        self.assertFalse(apply(SOUL_ACCEPT)["applied"])
        self.assertTrue(apply(SOUL_ACCEPT, 1)["applied"])
        self.assertFalse(apply(SOUL_DELIVER)["applied"])
        self.assertEqual(quantities([26349]), {26349: 8})
        self.assertEqual(apply(SOUL_DELIVER, 1)["completed"], [4290])
        self.assertFalse(apply(SOUL_DELIVER, 1)["applied"])
        self.assertEqual(quantities([26349]), {26349: 3})

        reopened = self.reopen()
        with reopened.connection() as db:
            progress = storage.load_locked(db, owner)
            self.assertTrue({631, 1579, 1581, 4289, 4290} <= set(progress["completed"]))
            payouts = db.execute(
                "SELECT reward_key,cycle_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s AND achievement_id=4290 ORDER BY cycle_key",
                (owner,),
            ).fetchall()
            self.assertEqual(
                payouts,
                [
                    {
                        "reward_key": "8039",
                        "cycle_key": f"cycle:{cycle}",
                        "delivered": True,
                    }
                    for cycle in (0, 1)
                ],
            )
