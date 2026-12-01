"""Otomai Scout equipment exchanges debit and deliver in one transaction."""

import json
from pathlib import Path
import struct

from postgres_case import PostgresCase
from wakfu_server.achievements import conversation_supplies as exchange
from wakfu_server.achievements import rewards, storage


SCOUT_CONTRACT = (
    Path(__file__).parents[1]
    / "wakfu_server/maps/native_quest_conversation_contracts.json"
)
HELMET = (1695, 4703, 11575, (9256, 12827, 14828), 2, 20373)
CLOAK = (1708, 4704, 11577, (9550, 20668, 20675), 2, 20374)
ARMOR = (2870, 4705, 11579, (17264, 17239, 18148), 20, 20371)


class OtomaiScoutExchangeTests(PostgresCase):
    @classmethod
    def setUpClass(cls):
        document = json.loads(SCOUT_CONTRACT.read_text())
        (cls.placement,) = [
            placement
            for placement in document["placements"]
            if placement["row"]["reference_id"] == 2873
        ]

    def setUp(self):
        super().setUp()
        account = self.store.register("scout-exchange-owner", "local-password")["id"]
        self.character = self.store.create_character(account, "Scout Exchange")
        self.owner = self.character["id"]
        self.row = self.placement["row"]
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s "
                "WHERE id=%s",
                (
                    *(
                        self.row[key]
                        for key in ("map_id", "instance_id", "x", "y", "z")
                    ),
                    self.owner,
                ),
            )
            self.character = self.store.character(account, self.owner, db)
            self.bag = db.execute(
                "SELECT uid FROM inventory_containers WHERE character_id=%s AND kind=0",
                (self.owner,),
            ).fetchone()["uid"]
            db.execute(
                "DELETE FROM inventory_items WHERE character_id=%s", (self.owner,)
            )

    def qualify(self, db, *quests):
        state = storage.load_locked(db, self.owner)
        state["completed"] = sorted(set(state["completed"]) | set(quests))
        state["running"] = [q for q in state["running"] if q not in quests]
        storage.store(db, self.owner, state)

    def load_materials(self, db, references, *, start=0, quantity=3):
        for slot, reference in enumerate(references, start=start):
            db.execute(
                "INSERT INTO inventory_items(character_id,reference,quantity,container,slot) "
                "VALUES (%s,%s,%s,%s,%s)",
                (self.owner, reference, quantity, self.bag, slot),
            )

    def counts(self, db):
        return {
            row["reference"]: row["quantity"]
            for row in db.execute(
                "SELECT reference,sum(quantity) AS quantity FROM inventory_items "
                "WHERE character_id=%s GROUP BY reference",
                (self.owner,),
            )
        }

    def settle(self, db, node_id, choice_id, *, placement=None):
        return exchange.settle_otomai_gear_recovery(
            db,
            self.store,
            self.character,
            self.placement if placement is None else placement,
            node_id=node_id,
            choice_id=choice_id,
        )

    def test_confirmations_debit_three_stacks_and_deliver_the_matching_gear(self):
        offers = (HELMET, CLOAK, ARMOR)
        with self.store.connection() as db:
            self.qualify(db, *(offer[0] for offer in offers))
            for index, (_, _, _, materials, cost, _) in enumerate(offers):
                self.load_materials(
                    db, materials, start=index * len(materials), quantity=cost + 1
                )

            for _, node, choice, materials, cost, equipment in offers:
                with self.subTest(equipment=equipment):
                    before = self.counts(db)
                    packets = self.settle(db, node, choice)
                    debits = [
                        struct.unpack(">qh", payload)[1]
                        for opcode, payload in packets
                        if opcode == 12470
                    ]
                    self.assertEqual(debits, [-cost] * len(materials))
                    for reference in materials:
                        before[reference] -= cost
                    before[equipment] = 1
                    self.assertEqual(self.counts(db), before)
            receipts = db.execute(
                "SELECT payload FROM character_achievement_events WHERE character_id=%s "
                "AND event_key LIKE 'otomai-scout-recovery:%%'",
                (self.owner,),
            ).fetchall()
            self.assertCountEqual(
                [row["payload"]["item_reference"] for row in receipts],
                [offer[-1] for offer in offers],
            )

    def test_cancel_wrong_current_node_and_foreign_actor_leave_materials_intact(self):
        _, node, choice, materials, _, _ = HELMET
        with self.store.connection() as db:
            self.qualify(db, HELMET[0])
            self.load_materials(db, materials)
            before = self.counts(db)
            foreign = dict(self.placement, row=dict(self.row, actor_id=-1))
            self.assertEqual(self.settle(db, node, 11576), [])
            self.assertEqual(self.settle(db, CLOAK[1], choice), [])
            self.assertEqual(self.settle(db, node, choice, placement=foreign), [])
            disconnected = dict(
                self.placement,
                graph=[edge for edge in self.placement["graph"] if edge[2] != node],
            )
            with self.assertRaisesRegex(ValueError, "published public Disciple"):
                self.settle(db, node, choice, placement=disconnected)
            self.assertEqual(self.counts(db), before)

    def test_missing_completion_and_missing_last_stack_never_charge(self):
        quest, node, choice, materials, cost, _ = ARMOR
        with self.store.connection() as db:
            self.load_materials(db, materials, quantity=cost)
            before = self.counts(db)
            with self.assertRaisesRegex(
                ValueError, "Complete the matching Otomai hunt"
            ):
                self.settle(db, node, choice)
            self.assertEqual(self.counts(db), before)

            self.qualify(db, quest)
            db.execute(
                "UPDATE inventory_items SET quantity=quantity-1 "
                "WHERE character_id=%s AND reference=%s",
                (self.owner, materials[-1]),
            )
            before = self.counts(db)
            with self.assertRaisesRegex(ValueError, "each requested trophy"):
                self.settle(db, node, choice)
            self.assertEqual(self.counts(db), before)

    def test_full_carried_bags_restore_all_materials_after_failed_reward(self):
        quest, node, choice, materials, _, _ = HELMET
        with self.store.connection() as db:
            self.qualify(db, quest)
            self.load_materials(db, materials)
            for bag in db.execute(
                "SELECT uid,capacity FROM inventory_containers "
                "WHERE character_id=%s AND kind IN (0,1,2,3)",
                (self.owner,),
            ).fetchall():
                db.execute(
                    "INSERT INTO inventory_items(character_id,reference,quantity,container,slot) "
                    "SELECT %s,2021,1,%s,slot FROM generate_series(%s::int,%s::int) slot",
                    (
                        self.owner,
                        bag["uid"],
                        len(materials) if bag["uid"] == self.bag else 0,
                        bag["capacity"] - 1,
                    ),
                )
            before = self.counts(db)
            with self.assertRaises(rewards.RewardCapacity):
                self.settle(db, node, choice)
            self.assertEqual(self.counts(db), before)
