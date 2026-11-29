"""Focused isolated checks for the follow-up basket, native boss receipt and artifact."""

import json
import os
from pathlib import Path

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server import quest_inventory
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.harvest_inventory import grant
from wakfu_server.postgres import Database
from wakfu_server.progression import XP_BY_LEVEL

from wakfu_server import misty_isle_savanna_research as research

HERE = Path(__file__).resolve().parent


class Savanna5342Tests(PostgresCase):
    def test_explicit_research_sequence_and_one_artifact(self):
        runtime = Database(
            os.environ["WAKFU_DATABASE_URL"],
            password_file=os.environ.get("WAKFU_DATABASE_PASSWORD_FILE"),
        )
        self.addCleanup(runtime.close)
        with runtime.connection() as db:
            release = db.execute(
                "SELECT revision,source_sha256,source_export,definition_count "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()
            definitions = db.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id=ANY(%s)",
                (release["revision"], [5332, 5341, 5342]),
            ).fetchall()
            dungeon = db.execute(
                "SELECT c.configuration FROM dungeon_runtime_active_configurations a "
                "JOIN dungeon_runtime_configurations c USING(route_key,policy_version) "
                "WHERE a.route_key='native_dungeon_199'"
            ).fetchone()["configuration"]
            self.assertEqual(
                [
                    row["ref_id"]
                    for row in dungeon["compiled_plan"]["rooms"][-1]["monsters"]
                    if row["role"] == "boss"
                ],
                [5638],
            )
            side_receipts = mission_toolkit.get_profile(db, "misty-isle-side-receipts")

        self.account = self.store.register("savanna-5342", "fixture-password")["id"]
        self.character = self.store.create_character(
            self.account, "Savanna Researcher"
        )["id"]
        self.generation = self.store.begin_session(self.account)
        self.store.select_character(self.account, self.generation, self.character)
        self.move(1420, research.DESK)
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
                    / "wakfu_server/achievements/mission_profiles/misty-isle-savanna-5342.json"
                ).read_text()
            )
            mission_toolkit.install(db, profile, activate=True)
            # Keep the exact existing D199 binding in the isolated fixture.
            side_receipts["bindings"] = [
                row for row in side_receipts["bindings"] if row["quest_id"] == 5342
            ]
            mission_toolkit.install(db, side_receipts, activate=True)
            db.execute("UPDATE characters SET level=230 WHERE id=%s", (self.character,))
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (XP_BY_LEVEL[230], self.character),
            )
            state = storage.load_locked(db, self.character)
            state["completed"] = [5332]
            storage.store(db, self.character, state)
            owner = self.store.character(self.account, self.character, db)
            mission_toolkit.settle(
                db, self.store, owner, "fixture-ready", "character_ready", 0
            )
            self.assertNotIn(5342, storage.load_locked(db, self.character)["running"])
            state = storage.load_locked(db, self.character)
            state["completed"].append(5341)
            state["completion_dates"]["5341"] = int(self.store.clock() * 1000)
            storage.store(db, self.character, state)
            mission_toolkit.settle_completions(db, self.store, owner, [5341])
            self.assertIn(5342, storage.load_locked(db, self.character)["running"])
            for reference in [31772, 31830]:
                grant(
                    db,
                    self.store.character(self.account, self.character, db),
                    reference,
                    10,
                )
        with self.assertRaisesRegex(ValueError, "Vesperal Tusk"):
            self.command("deliver")
        self.assertEqual(self.stock(), {31772: 10, 31830: 10})
        with self.store.connection() as db:
            grant(db, self.store.character(self.account, self.character, db), 31773, 1)
        with self.assertRaisesRegex(ValueError, "research notes"):
            self.command("inspect")
        self.command("deliver")
        self.command("deliver")
        self.assertEqual(self.stock(), {})
        self.assertIn(11273, self.objectives())
        self.move(1420, research.EXAMINATION)
        self.command("inspect")
        self.move(1420, research.DESK)
        self.command("brief")
        with self.assertRaisesRegex(ValueError, "Timo"):
            self.command("report")
        self.move(1422, (0, 0, 0), instance=7)
        with self.store.connection() as db:
            actor = self.store.character(self.account, self.character, db)
            mission_toolkit.settle(
                db, self.store, actor, "wrong-dungeon", "dungeon_completed", 198
            )
            self.assertNotIn(
                11276, storage.load_locked(db, self.character)["objectives"]
            )
            mission_toolkit.settle(
                db, self.store, actor, "native-d199-finale", "dungeon_completed", 199
            )
        self.assertIn(11276, self.objectives())
        self.move(1420, research.DESK)
        self.command("report")
        self.command("report")
        current = self.store.character(self.account, self.character)
        self.assertEqual(quest_inventory.quantity(current, [32422]), 1)
        with self.store.connection() as db:
            self.assertIn(5342, storage.load_locked(db, self.character)["completed"])
            rewards = db.execute(
                "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=5342 ORDER BY reward_key",
                (self.character,),
            ).fetchall()
        self.assertEqual(
            rewards,
            [
                {"reward_key": "10222", "delivered": True},
                {"reward_key": "10223", "delivered": True},
            ],
        )

    def move(self, map_id, position, instance=0):
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
                (map_id, instance, *position, self.character),
            )

    def stock(self):
        actor = self.store.character(self.account, self.character)
        return {
            row["reference"]: row["quantity"]
            for row in actor["inventory_items"]
            if row["reference"] in {31772, 31773, 31830}
        }

    def objectives(self):
        with self.store.connection() as db:
            return storage.load_locked(db, self.character)["objectives"]

    def command(self, order):
        return research.receive(
            self.store,
            self.account,
            self.generation,
            self.store.character(self.account, self.character),
            f"!supplies savanna research {order}",
            loaded=True,
            blocked=False,
        )
