"""Isolated settlement check for the local Savanna station and exact Crypt crossing."""

import json
import os
from pathlib import Path
import struct

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server import generic_transports, mission_transport
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.harvest_inventory import grant
from wakfu_server.postgres import Database
from wakfu_server.progression import XP_BY_LEVEL

from wakfu_server import misty_isle_savanna as savanna
from wakfu_server import transport_criteria as reviewed_transport

HERE = Path(__file__).resolve().parent


class Savanna5341Tests(PostgresCase):
    def test_lunafish_crypt_and_terminal_use_exact_authority(self):
        source = Database(
            os.environ["WAKFU_DATABASE_URL"],
            password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
        )
        self.addCleanup(source.close)
        with source.connection() as db:
            release = db.execute(
                "SELECT revision,source_sha256,source_export,definition_count "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()
            definitions = db.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id=ANY(%s)",
                (release["revision"], [5332, 5341]),
            ).fetchall()
        self.account = self.store.register("savanna-5341", "fixture-password")["id"]
        self.character = self.store.create_character(self.account, "Savanna Tester")[
            "id"
        ]
        self.generation = self.store.begin_session(self.account)
        self.store.select_character(self.account, self.generation, self.character)
        self.move(1401, (-18, -68, 4))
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
            for row in definitions:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions "
                    "(revision,definition_id,data) VALUES(%s,%s,%s)",
                    (release["revision"], row["definition_id"], Jsonb(row["data"])),
                )
            profile = json.loads(
                (
                    HERE.parent
                    / "wakfu_server/achievements/mission_profiles/misty-isle-savanna-5341.json"
                ).read_text()
            )
            mission_toolkit.install(db, profile, activate=True)
            db.execute("UPDATE characters SET level=230 WHERE id=%s", (self.character,))
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (XP_BY_LEVEL[230], self.character),
            )
        with self.assertRaisesRegex(ValueError, "headquarters assignment"):
            self.command("start")
        with self.store.connection() as db:
            current = storage.load_locked(db, self.character)
            current["completed"] = [5332]
            storage.store(db, self.character, current)
            actor = self.store.character(self.account, self.character, db)
            grant(db, actor, 31811, 2)
        self.command("start")
        self.assertIn(5341, self.journal()["running"])
        with self.assertRaisesRegex(ValueError, "collect the Odd Fruit"):
            self.command("fruit")
        self.command("fish")
        self.command("fish")
        self.assertIn(11268, self.journal()["objectives"])
        self.assertEqual(self.stock(), 1)

        self.move(1401, (28, -53, 4))
        self.cross(day=True)
        self.cross(day=False)
        self.assertNotIn(11270, self.journal()["objectives"])
        self.move(1437, (0, -5, 0))
        with self.assertRaisesRegex(ValueError, "after completing Brossar"):
            self.command("report")

        self.move(1401, (-18, -68, 4))
        with self.store.connection() as db:
            # The actual timed harvest producer is covered by
            # test_misty_isle_fruit_harvest. Preserve its existing result here.
            state = storage.load_locked(db, self.character)
            state["objectives"] = sorted({*state["objectives"], 11272})
            storage.store(db, self.character, state)
        self.command("fruit")
        self.move(1401, (28, -53, 4))
        self.cross(day=False)
        self.assertIn(11270, self.journal()["objectives"])
        self.move(1437, (0, -5, 0), instance=7)
        with self.assertRaisesRegex(ValueError, "Stand beside"):
            self.command("report")
        self.move(1437, (0, -5, 0))
        self.command("report")
        self.command("report")
        self.assertIn(5341, self.journal()["completed"])
        with self.store.connection() as db:
            rewards = db.execute(
                "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=5341 ORDER BY reward_key",
                (self.character,),
            ).fetchall()
        self.assertEqual(
            rewards,
            [
                {"reward_key": "10224", "delivered": True},
                {"reward_key": "10225", "delivered": True},
            ],
        )

    def move(self, map_id, position, instance=0):
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
                (map_id, instance, *position, self.character),
            )

    def command(self, order):
        return savanna.receive(
            self.store,
            self.account,
            self.generation,
            self.store.character(self.account, self.character),
            f"!supplies savanna {order}",
            loaded=True,
            blocked=False,
        )

    def journal(self):
        with self.store.connection() as db:
            return storage.load_locked(db, self.character)

    def stock(self):
        actor = self.store.character(self.account, self.character)
        return sum(
            item["quantity"]
            for item in actor["inventory_items"]
            if item["reference"] == 31811
        )

    def cross(self, *, day):
        actor = self.store.character(self.account, self.character)
        packet = struct.pack(">qiBi", 35082, 4719, 0, 2)

        def resolve():
            return generic_transports.resolve(
                actor,
                packet,
                source_allowed=lambda current, source: (
                    (current["x"], current["y"], current["z"])
                    == tuple(source[axis] for axis in "xyz")
                ),
                criterion_evaluator=lambda criterion, current, _: reviewed_transport.evaluate(
                    criterion, current, now_ms=1_800_000 if day else 5_400_000
                ),
            )

        if day:
            with self.assertRaisesRegex(ValueError, "access criterion"):
                resolve()
            return
        landed, _ = mission_transport.transition(
            self.store,
            self.account,
            self.generation,
            actor,
            resolve(),
            native_zaap=False,
        )
        self.assertEqual((landed["map_id"], landed["instance_id"]), (1437, 0))
