"""Exercise the private Fleaster group through durable ordinary settlement."""

from collections import Counter
import json
from pathlib import Path
from types import SimpleNamespace

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server.achievements import catalog, combat_adapter, local_fleaster, storage
from wakfu_server.achievements import source_quest_encounters as source
from wakfu_server.combat import fight_store
from wakfu_server.combat.combat_group_store import PersistentGroups


class LocalFleasterPostgresTests(PostgresCase):
    def test_private_group_reuses_only_the_current_wave_and_counts_victory_once(self):
        account = self.store.register("fleaster-owner", "isolated-password")["id"]
        owner = self.store.create_character(account, "Fair Hunter")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        other_account = self.store.register("fleaster-other", "isolated-password")["id"]
        other_id = self.store.create_character(other_account, "Other Hunter")["id"]

        document = next(
            item
            for item in source.registered_documents()
            if any(row["id"] == local_fleaster.BINDING for row in item["bindings"])
        )
        (row,) = document["bindings"]
        (definition,) = document["definitions"]
        rules = json.loads(
            Path(catalog.__file__).with_name("qualified_rules.json").read_bytes()
        )
        rules["definitions"] = [
            rule
            for rule in rules["definitions"]
            if rule["definition_id"] in (2611, 3299)
        ]
        rules["variable_bindings"] = [
            binding
            for binding in rules["variable_bindings"]
            if binding["variable_id"] == 559
        ]
        groups = PersistentGroups(self.store)
        with self.store.connection() as db:
            revision = document["native_metadata_revision"]
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": "Fleaster native definition"}),
                    b"isolated source",
                    1,
                ),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,%s,%s)",
                (revision, definition["d"], Jsonb({"native": definition})),
            )
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s) "
                "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                (catalog.SETTING, Jsonb(rules)),
            )
            source.publish(db, document, revision)
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s WHERE id=ANY(%s)",
                (local_fleaster.MAP, *local_fleaster.POSITION, [owner, other_id]),
            )
            current = self.store.character(account, owner, db)
            foreign = self.store.character(other_account, other_id, db)
            state = storage.load_locked(db, owner)
            state["running"].extend((2611, 3299))
            state["variables"]["559"] = 24
            storage.store(db, owner, state)
            with self.assertRaisesRegex(ValueError, "Fleaster hunt is active"):
                local_fleaster.start(db, self.store, groups, foreign, row)
            first = local_fleaster.start(db, self.store, groups, current, row)
            self.assertTrue(first["manual_attack"])
            self.assertEqual(
                local_fleaster.start(db, self.store, groups, current, row), first
            )
            receipt = db.execute(
                "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                (owner, f"quest-source-actor:{-first['target']['id']}"),
            ).fetchone()["payload"]
            original, key = receipt["members"], tuple(receipt["group_key"])
            self.assertEqual(
                Counter(item["ref"] for item in original), {3644: 2, 3645: 3, 3646: 3}
            )
            published = [dict(key=key, members=original)]
            self.assertEqual(source.visible_groups(db, published, owner), published)
            self.assertEqual(source.visible_groups(db, published, other_id), [])
            self.assertTrue(source.admit(db, current, original, key))
            self.assertTrue(source.solo_source_group(db, current, original, key))
            with self.assertRaisesRegex(ValueError, "another character"):
                source.admit(db, foreign, original, key)
            self.assertEqual(storage.load_locked(db, owner)["variables"]["559"], 24)

        fight_id = fight_store.create(
            self.store,
            account,
            generation,
            owner,
            on_created=lambda db, identity: source.bind_fight(
                db, self.store, current, identity, original, key, generation=generation
            ),
        )
        lease, claimed = groups.claim(key, generation, fight_id)
        self.assertEqual(list(claimed), original)
        fight = SimpleNamespace(
            id=fight_id,
            phase="finished",
            winner=0,
            actors={
                owner: SimpleNamespace(
                    id=owner, controlled=True, owner_id=account, team=0, hp=1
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
        participants = [dict(account_id=account, character_id=owner)]
        with self.store.connection() as db:
            with self.assertRaisesRegex(ValueError, "existing Fleaster group"):
                local_fleaster.start(db, self.store, groups, current, row)
            self.assertTrue(groups.finish(lease, defeated=True, db=db))
            fight_store.finish(self.store, db, account, generation, owner, fight_id)
            with self.assertRaisesRegex(
                ValueError, "event identity conflicts"
            ), db.transaction():
                local_fleaster.start(db, self.store, groups, current, row)
            self.assertEqual(storage.load_locked(db, owner)["variables"]["559"], 24)
            combat_adapter.settle_participants(
                db, self.store, fight, participants, original
            )
            progress = storage.load_locked(db, owner)
            self.assertEqual(progress["variables"]["559"], 32)
            self.assertIn(2611, progress["completed"])
            self.assertIn(5177, progress["objectives"])
            self.assertIn(3299, progress["running"])
            combat_adapter.settle_participants(
                db, self.store, fight, participants, original
            )
            self.assertEqual(storage.load_locked(db, owner), progress)
            self.assertNotIn("559", storage.load_locked(db, other_id)["variables"])
            self.assertEqual(
                db.execute(
                    "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                    "FROM character_achievement_reward_outbox WHERE character_id=%s AND achievement_id=2611",
                    (owner,),
                ).fetchall(),
                [dict(reward_key="4156", delivered=True)],
            )

        reopened = self.reopen()
        next_generation = reopened.begin_session(account)
        selected = reopened.select_character(account, next_generation, owner)
        with reopened.connection() as db:
            self.assertEqual(storage.load_locked(db, owner), progress)
            second = local_fleaster.start(
                db, reopened, PersistentGroups(reopened), selected, row
            )
            self.assertNotEqual(second["target"]["id"], first["target"]["id"])
            self.assertEqual(
                [
                    record["event_key"]
                    for record in db.execute(
                        "SELECT event_key FROM character_achievement_events WHERE character_id=%s "
                        "AND starts_with(event_key,%s) ORDER BY event_key",
                        (owner, "quest-source-created:fair-fleaster-counter:"),
                    ).fetchall()
                ],
                [
                    "quest-source-created:fair-fleaster-counter:24",
                    "quest-source-created:fair-fleaster-counter:32",
                ],
            )
