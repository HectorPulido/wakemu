"""Original Savanna fruit occupation against a disposable database."""

import os
import struct

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server import quest_inventory, resource_collect
from wakfu_server.achievements import storage
from wakfu_server.progression import XP_BY_LEVEL
from wakfu_server.postgres import Database
from wakfu_server.profession_store import ensure_learned
from wakfu_server.wire import proto_field


class MistyIsleFruitHarvestTests(PostgresCase):
    def test_exact_timed_fruit_and_hidden_goal_commit_once(self):
        with_runtime = Database(
            os.environ["WAKFU_DATABASE_URL"],
            password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
        )
        self.addCleanup(with_runtime.close)
        with with_runtime.connection() as db:
            release = db.execute(
                "SELECT revision,source_sha256,source_export,definition_count "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()
            source = db.execute(
                "SELECT data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id=5341",
                (release["revision"],),
            ).fetchone()["data"]

        account = self.store.register("misty-fruit", "fixture-password")["id"]
        character_id = self.store.create_character(account, "Misty Harvester")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character_id)
        ensure_learned(self.store, account, generation, character_id, [64])
        clock = [self.store.clock()]
        self.store.clock = lambda: clock[0]
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (
                    release["revision"],
                    Jsonb(release["source_sha256"]),
                    release["source_export"],
                    release["definition_count"],
                ),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions "
                "(revision,definition_id,data) VALUES(%s,5341,%s)",
                (release["revision"], Jsonb(source)),
            )
            db.execute(
                "UPDATE characters SET level=230,map_id=1401,instance_id=0,x=4,y=-42,z=4 WHERE id=%s",
                (character_id,),
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (XP_BY_LEVEL[230], character_id),
            )
            db.execute(
                "INSERT INTO planted_resources "
                "(resource_uid,map_id,instance_id,x,y,z,resource_reference,stage,creation_time) "
                "VALUES(9001,1401,0,4,-43,4,843,3,777)"
            )

        packet = (
            proto_field(8, 2332) + proto_field(16, 4) + proto_field(24, (1 << 64) - 43)
        )

        def reserve():
            prepared = resource_collect.prepare(
                self.store,
                account,
                generation,
                character_id,
                packet,
                reachable=lambda _character, _resource: True,
            )
            return resource_collect.reserve(self.store, account, generation, prepared)

        with self.assertRaisesRegex(ValueError, "requires its active quest"):
            reserve()
        with self.store.connection() as db:
            state = storage.load_locked(db, character_id)
            state.update(running=[5341], completed=[5332])
            storage.store(db, character_id, state)
            baseline_objectives = state["objectives"]
            db.execute("UPDATE planted_resources SET stage=4 WHERE resource_uid=9001")
        with self.assertRaisesRegex(ValueError, "does not belong"):
            reserve()
        with self.store.connection() as db:
            db.execute("UPDATE planted_resources SET stage=3 WHERE resource_uid=9001")

        ticket = reserve()
        self.assertEqual(ticket["duration_ms"], 3000)
        cancelled = resource_collect.complete(
            self.store, ticket, struct.pack(">Bh", 3, 3)
        )
        self.assertFalse(cancelled["applied"])
        with self.store.connection() as db:
            self.assertNotIn(11272, storage.load_locked(db, character_id)["objectives"])

        ticket = reserve()
        done = struct.pack(">Bh", 2, 3)
        with self.assertRaises(resource_collect.HarvestNotReady):
            resource_collect.complete(self.store, ticket, done)
        clock[0] += 3
        result = resource_collect.complete(self.store, ticket, done)
        self.assertTrue(result["applied"])
        self.assertEqual(result["outcome"]["quantity"], 1)
        self.assertEqual(result["outcome"]["item_reference"], 32405)
        self.assertEqual(result["outcome"]["xp"], 0)
        self.assertEqual(result["world_packets"], [])
        self.assertFalse(resource_collect.complete(self.store, ticket, done)["applied"])

        with self.store.connection() as db:
            state = storage.load_locked(db, character_id)
            self.assertEqual(state["objectives"], sorted([*baseline_objectives, 11272]))
            current = self.store.character(account, character_id, db)
            self.assertEqual(quest_inventory.quantity(current, [32405]), 1)
            proof = db.execute(
                "SELECT result FROM resource_harvest_receipts WHERE token=%s",
                (ticket["token"],),
            ).fetchone()["result"]
            self.assertEqual(proof["item_reference"], 32405)
            self.assertEqual(proof["quantity"], 1)
            tree = db.execute(
                "SELECT stage,creation_time FROM planted_resources WHERE resource_uid=9001"
            ).fetchone()
            self.assertEqual(tree, {"stage": 3, "creation_time": 777})
        with self.assertRaisesRegex(ValueError, "unfinished collection"):
            reserve()
