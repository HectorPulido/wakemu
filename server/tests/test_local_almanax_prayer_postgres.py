"""Earn the Almanax milestone through distinct authenticated prayer cycles."""

from datetime import timedelta
from unittest.mock import patch

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server import native_catalog, npc_world
from wakfu_server.achievements import local_almanax_prayer as prayer, storage
from wakfu_server.progression import XP_BY_LEVEL


class LocalAlmanaxPrayerPostgresTests(PostgresCase):
    def test_fifty_prayers_deliver_the_milestone_once(self):
        store = self.store
        account = store.register("almanax-owner", "test-password")["id"]
        owner = store.create_character(account, "Almanax Owner")["id"]
        generation = store.begin_session(account, ttl=60 * 86400)
        store.select_character(account, generation, owner)
        with native_catalog._database().connection() as published:
            published_revision = published.execute(
                "SELECT revision FROM native_quest_metadata_releases "
                "ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()["revision"]
            definitions = published.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id IN (4249,5259)",
                (published_revision,),
            ).fetchall()
        with store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES (%s,%s,%s,%s)",
                (published_revision, Jsonb({}), b"test subset", len(definitions)),
            )
            for definition in definitions:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions VALUES (%s,%s,%s)",
                    (
                        published_revision,
                        definition["definition_id"],
                        Jsonb(definition["data"]),
                    ),
                )
            db.execute(
                "UPDATE characters SET map_id=749,instance_id=0,x=4,y=4,z=0,level=10 "
                "WHERE id=%s",
                (owner,),
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (XP_BY_LEVEL[10], owner),
            )
            prayer.publish(db)

        def attend(lease):
            with store.connection() as db:
                altar = prayer._placement(db)
                character = store.character(account, owner, db)
                session, _ = npc_world.begin(
                    lambda: character, lambda: (altar,), prayer.ACTOR, prayer.ACTION
                )
                session.almanax_action_id = prayer.ACTION
                return prayer.settle(
                    db,
                    store,
                    account,
                    lease,
                    owner,
                    session,
                    action_id=prayer.ACTION,
                    node_id=prayer.NODE,
                    choice_id=prayer.CHOICE,
                )

        first_day = store.now()
        for offset in range(51):
            moment = first_day + timedelta(days=offset)
            with patch.object(store, "clock", return_value=moment.timestamp()):
                attend(generation)
                if offset in (0, 49, 50):
                    attend(generation)
                    with store.connection() as db:
                        journal = storage.load_locked(db, owner)
                    self.assertEqual(
                        journal["variables"][prayer.PRAYER_COUNTER], offset + 1
                    )
                    self.assertEqual(
                        prayer.MILESTONE in journal["completed"], offset >= 49
                    )
        generation = store.begin_session(account)
        store.select_character(account, generation, owner)
        with store.connection() as db:
            journal = storage.load_locked(db, owner)
            self.assertIn(prayer.MILESTONE_OBJECTIVE, journal["objectives"])
            reward_rows = db.execute(
                "SELECT achievement_id, reward_key, count(*) AS delivered "
                "FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id IN (4249,5259) "
                "AND delivered_at IS NOT NULL GROUP BY achievement_id,reward_key",
                (owner,),
            ).fetchall()
            self.assertCountEqual(
                [
                    (row["achievement_id"], row["reward_key"], row["delivered"])
                    for row in reward_rows
                ],
                [(4249, "7975", 1), (5259, "9915", 51), (5259, "9916", 51)],
            )
            cycles = db.execute(
                "SELECT count(*) AS completed FROM character_recurring_mission_cycles "
                "WHERE character_id=%s AND definition_id=5259 AND completed_at_ms IS NOT NULL",
                (owner,),
            ).fetchone()
            self.assertEqual(cycles["completed"], 51)
