"""A locked dungeon gate charges one member, once, in the owned run."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import struct
from threading import Barrier
import unittest
from unittest.mock import patch

from postgres_case import PostgresCase
import test_dungeon_progression as fixture
from wakfu_server import dungeon_gate_payment as payment
from wakfu_server.dungeon_entry_payment import InsufficientEntranceItems
from wakfu_server.dungeon_keyed_gate import GATES
from wakfu_server.inventory_items import grant


class GateReceiptTests(unittest.TestCase):
    def test_shared_passage_uses_one_receipt(self):
        left, right = GATES[1092][33398], GATES[1092][33399]
        self.assertNotEqual(left.approach, right.approach)
        self.assertEqual(payment._key(88, left), payment._key(88, right))
        self.assertEqual(payment._receipt(88, left, 7), payment._receipt(88, right, 7))
        single = GATES[1399][34824]
        self.assertEqual(payment._key(88, single), "dungeon-keyed-gate:88:34824")
        self.assertEqual(payment._receipt(88, single, 7)["object_id"], 34824)


class DungeonGatePaymentTests(PostgresCase):
    player = fixture.DungeonProgressionPostgresTests.player
    party = fixture.DungeonProgressionPostgresTests.party

    def make_run(self, gate, template, entry):
        route = f"native_dungeon_{gate.dungeon_id}"
        members, party = self.party(2)
        leader = members[0]["character"]["id"]
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO dungeon_context_policy_versions VALUES "
                "(%s,%s,%s,%s,0,0,2,false,false,false,'{}','test gate')",
                (route, gate.version, template, gate.dungeon_id),
            )
            instance = db.execute(
                "INSERT INTO dungeon_instances(party_id,party_revision,created_by_character_id,"
                "template_id,definition_id,entry_map_id,entry_object_id,entry_destination_id,"
                "start_map_id,context_route_key,context_policy_version) VALUES "
                "(%s,1,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING instance_id",
                (
                    party,
                    leader,
                    template,
                    gate.dungeon_id,
                    *entry,
                    gate.map_id,
                    route,
                    gate.version,
                ),
            ).fetchone()["instance_id"]
            db.execute(
                "INSERT INTO dungeon_room_runs(instance_id,party_id,catalog_hash,rooms) "
                "VALUES(%s,%s,%s,'[{}]')",
                (instance, party, "a" * 64),
            )
            for member in members:
                character = member["character"]
                db.execute(
                    "INSERT INTO dungeon_instance_members(instance_id,party_id,character_id,"
                    "session_generation,party_revision,role) VALUES(%s,%s,%s,%s,1,%s)",
                    (
                        instance,
                        party,
                        character["id"],
                        member["generation"],
                        "leader" if character["id"] == leader else "member",
                    ),
                )
                db.execute(
                    "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
                    (gate.map_id, instance, *gate.approach, character["id"]),
                )
                character.update(
                    map_id=gate.map_id,
                    instance_id=instance,
                    **dict(zip("xyz", gate.approach)),
                )
        return members, instance

    def give_key(self, member, gate):
        character = member["character"]
        return grant(
            self.store,
            member["account"],
            member["generation"],
            character["id"],
            reference=gate.item,
            quantity=1,
            allowed_references={gate.item},
            container=character["inventory_containers"][0]["uid"],
            slot=0,
        )

    def test_possession_only_opens_for_the_party_without_consuming_the_key(self):
        gate = GATES[1332][33179]
        self.assertEqual((gate.item, gate.consume, gate.action), (29549, False, 1))
        members, instance = self.make_run(gate, 176, (1342, 33257, 4489))

        def use(member, source=gate):
            return payment.settle(
                self.store, member["character"], source, generation=member["generation"]
            )[1]

        with self.assertRaises(InsufficientEntranceItems):
            use(members[0])
        key = self.give_key(members[1], gate)
        with self.assertRaisesRegex(ValueError, "Unregistered"):
            use(members[1], replace(gate, consume=True))
        self.assertEqual(use(members[1]), [])
        self.assertEqual(use(members[0]), [])
        with self.store.connection() as db:
            self.assertTrue(payment.opened(db, instance, gate))
            self.assertEqual(
                db.execute(
                    "SELECT quantity FROM inventory_items WHERE uid=%s AND reference=29549",
                    (key["uid"],),
                ).fetchone(),
                {"quantity": 1},
            )
            self.assertEqual(
                db.execute(
                    "SELECT payload->'consumed' AS consumed FROM character_achievement_events "
                    "WHERE event_key=%s",
                    (payment._key(instance, gate),),
                ).fetchall(),
                [{"consumed": False}],
            )

    def test_party_race_charges_one_key_only_after_an_authorized_commit(self):
        gate = GATES[1399][34824]
        self.assertEqual((gate.item, gate.approach), (31218, (-8, -85, 0)))
        members, instance = self.make_run(gate, 183, (1393, 34667, 4578))
        leader = members[0]["character"]["id"]

        def pay(member):
            return payment.settle(
                self.store, member["character"], gate, generation=member["generation"]
            )[1]

        with self.assertRaisesRegex(ValueError, "Invalid inventory session"):
            pay(dict(members[0], generation="stale"))
        with self.assertRaises(InsufficientEntranceItems):
            pay(members[0])
        with self.store.connection() as db:
            self.assertFalse(payment.opened(db, instance, gate))
            db.execute("UPDATE characters SET y=-84 WHERE id=%s", (leader,))
        with self.assertRaisesRegex(ValueError, "Stand at"):
            pay(members[0])
        with self.store.connection() as db:
            db.execute("UPDATE characters SET y=-85 WHERE id=%s", (leader,))
        for member in members:
            self.give_key(member, gate)
        with patch.object(payment.storage, "record_event", return_value=False):
            with self.assertRaisesRegex(ValueError, "already recorded"):
                pay(members[0])

        barrier = Barrier(2)

        def simultaneous(member):
            barrier.wait(timeout=5)
            return pay(member)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(simultaneous, members))
        self.assertEqual(sorted(map(len, results)), [0, 1])
        [(opcode, body)] = results[0] + results[1]
        self.assertEqual((opcode, struct.unpack(">qh", body)[1]), (12470, -1))
        for member in members:
            self.assertEqual(pay(member), [])
        with self.store.connection() as db:
            self.assertTrue(payment.opened(db, instance, gate))
            self.assertFalse(payment.opened(db, instance + 1, gate))
            self.assertEqual(
                db.execute(
                    "SELECT sum(quantity) AS remaining FROM inventory_items WHERE reference=%s",
                    (gate.item,),
                ).fetchone()["remaining"],
                1,
            )
            db.execute(
                "UPDATE character_achievement_events SET signature=%s WHERE event_key=%s",
                ("0" * 64, payment._key(instance, gate)),
            )
            with self.assertRaisesRegex(ValueError, "receipt"):
                payment.opened(db, instance, gate)
