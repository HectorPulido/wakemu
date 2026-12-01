"""Isolated PostgreSQL coverage for the original personal Astrub dock hunt."""

from types import SimpleNamespace

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server.achievements import source_quest_encounters as source, storage
from wakfu_server.objectives import environmental_recurring_storage as recurring
from wakfu_server.objectives import local_pirate_crew as pirate


class LocalPirateCrewPostgresTests(PostgresCase):
    def test_owned_daily_offer_formation_rewards_and_reconnect_are_once_only(self):
        from wakfu_server import character_levels
        from wakfu_server.combat import fight_store
        from wakfu_server.combat.combat_group_store import PersistentGroups
        from wakfu_server.maps import weekly_hunter_npc

        account = self.store.register("pirate-owner", "isolated-password")["id"]
        character_id = self.store.create_character(account, "Pirate Owner")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character_id)
        other_account = self.store.register("pirate-other", "isolated-password")["id"]
        other_id = self.store.create_character(other_account, "Other Owner")["id"]
        other_generation = self.store.begin_session(other_account)
        self.store.select_character(other_account, other_generation, other_id)

        document = next(
            item
            for item in source.registered_documents()
            if any(row["id"] == pirate.BINDING for row in item["bindings"])
        )
        definition = next(
            item for item in document["definitions"] if item["d"] == pirate.DEFINITION
        )
        revision = document["native_metadata_revision"]
        npc = None
        now_ms = int(self.store.now().timestamp() * 1000)
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": "original local pirate challenge"}),
                    b"isolated source",
                    1,
                ),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                "VALUES(%s,%s,%s)",
                (revision, pirate.DEFINITION, Jsonb({"native": definition})),
            )
            source.publish(db, document, revision)
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s) "
                "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                (pirate.SETTING, Jsonb({"enabled": True, "policy": pirate.POLICY})),
            )
            db.execute(
                "INSERT INTO recurring_hunter_contracts "
                "(definition_id,version,objective_id,minimum_level,required_distinct,anchor_ms,"
                "period_ms,cooldown_ms,interpretation_policy,source_authority) "
                "VALUES(4165,1,8652,51,3,1475452800000,86400000,0,%s,%s)",
                (
                    pirate.POLICY,
                    "Original native offer and reward digest " + pirate.ARCHIVE_SHA256,
                ),
            )
            for reference, label in zip(
                (5914, 4905, 4906), ("captain", "crew-a", "crew-b")
            ):
                db.execute(
                    "INSERT INTO recurring_hunter_targets VALUES(4165,1,%s,%s)",
                    (reference, "isolated." + label),
                )
            for reward in pirate.REWARDS:
                db.execute(
                    "INSERT INTO recurring_hunter_rewards VALUES(4165,1,%s,%s,%s,%s,%s)",
                    reward,
                )
            npc = db.execute(
                "SELECT * FROM world_native_npc_placements WHERE actor_id=%s AND enabled",
                (weekly_hunter_npc.ACTOR,),
            ).fetchone()
            self.assertIsNotNone(npc)
            for identity in (character_id, other_id):
                db.execute(
                    "UPDATE characters SET level=51,map_id=%s,instance_id=0,x=%s,y=%s,z=%s WHERE id=%s",
                    (npc["map_id"], npc["x"], npc["y"], npc["z"], identity),
                )
                db.execute(
                    "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                    (character_levels.XP_BY_LEVEL[51], identity),
                )
            character = self.store.character(account, character_id, db)
            packets = pirate.receive(db, self.store, character, accept=True)
            self.assertTrue(packets)
            acceptance = pirate.current_scope(db, character)
            self.assertIsNotNone(acceptance)
            replay = recurring.accept_from_receipt(
                db,
                self.store,
                character,
                pirate.DEFINITION,
                receipt_key=acceptance["receipt_key"],
            )
            self.assertFalse(replay["applied"])

        groups = PersistentGroups(self.store)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s WHERE id=%s",
                (pirate.MAP, *pirate.POSITION, character_id),
            )
            character = self.store.character(account, character_id, db)
            row = pirate.binding()
            result = source._finish_action(db, self.store, groups, character, row)
            target = result["target"]
            receipt = db.execute(
                "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                (character_id, f"quest-source-actor:{-target['id']}"),
            ).fetchone()["payload"]
            self.assertEqual(
                [(m["ref"], m["level"]) for m in receipt["members"]],
                list(pirate.FORMATION),
            )
            original = receipt["members"]
            key = tuple(receipt["group_key"])
            self.assertTrue(source.admit(db, character, original, key))
            with self.assertRaisesRegex(ValueError, "another character"):
                source.admit(
                    db, self.store.character(other_account, other_id, db), original, key
                )

        fight_id = fight_store.create(
            self.store,
            account,
            generation,
            character_id,
            on_created=lambda db, identity: source.bind_fight(
                db,
                self.store,
                character,
                identity,
                original,
                key,
                generation=generation,
            ),
        )
        lease, claimed = groups.claim(key, generation, fight_id)
        self.assertEqual(list(claimed), original)
        fight = SimpleNamespace(
            id=fight_id,
            phase="finished",
            winner=0,
            actors={
                character_id: SimpleNamespace(
                    id=character_id,
                    controlled=True,
                    owner_id=account,
                    team=0,
                    pve_withdrawn=False,
                ),
                **{
                    member["id"]: SimpleNamespace(
                        id=member["id"], controlled=False, team=1, hp=0
                    )
                    for member in original
                },
            },
            events=[{"kind": "death", "actor_id": member["id"]} for member in original],
        )
        with self.store.connection() as db:
            groups.finish(lease, defeated=True, db=db)
            fight_store.finish(
                self.store, db, account, generation, character_id, fight_id
            )
            other = self.store.character(other_account, other_id, db)
            self.assertEqual(source.settle(db, self.store, other, fight, original), [])
            with self.assertRaisesRegex(ValueError, "original encounter"):
                source.settle(db, self.store, character, fight, original[:-1])
            self.assertNotIn(
                pirate.DEFINITION, storage.load_locked(db, character_id)["completed"]
            )
            settled = source.settle(db, self.store, character, fight, original)
            self.assertTrue(settled)
            self.assertEqual(
                source.settle(db, self.store, character, fight, original), []
            )
            progress = storage.load_locked(db, character_id)
            self.assertIn(pirate.DEFINITION, progress["completed"])
            self.assertIn(pirate.OBJECTIVE, progress["objectives"])
            rewards = db.execute(
                "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=%s ORDER BY reward_key",
                (character_id, pirate.DEFINITION),
            ).fetchall()
            self.assertEqual([item["reward_key"] for item in rewards], ["7793", "7794"])
            self.assertTrue(all(item["delivered"] for item in rewards))
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM recurring_hunter_victories "
                    "WHERE character_id=%s AND definition_id=%s AND period_index=%s",
                    (character_id, pirate.DEFINITION, acceptance["period"]),
                ).fetchone()["n"],
                3,
            )

        reopened = self.reopen()
        next_generation = reopened.begin_session(account)
        selected = reopened.select_character(account, next_generation, character_id)
        with reopened.connection() as db:
            persisted = storage.load_locked(db, character_id)
            self.assertIn(pirate.DEFINITION, persisted["completed"])
            self.assertIn(pirate.OBJECTIVE, persisted["objectives"])
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM character_achievement_reward_outbox "
                    "WHERE character_id=%s AND achievement_id=%s",
                    (character_id, pirate.DEFINITION),
                ).fetchone()["n"],
                2,
            )
        self.assertEqual(selected["id"], character_id)
