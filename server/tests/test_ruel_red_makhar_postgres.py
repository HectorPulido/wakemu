"""Isolated PostgreSQL coverage for owner-bound Red Makhar settlement."""

from types import SimpleNamespace

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server.achievements import ruel_red_makhar as makhar
from wakfu_server.achievements import source_quest_encounters as source
from wakfu_server.achievements import storage


class RuelRedMakharPostgresTests(PostgresCase):
    def test_owner_formation_receipt_settles_once_and_reloads(self):
        from wakfu_server import character_levels
        from wakfu_server.combat import fight_store
        from wakfu_server.combat.combat_group_store import PersistentGroups
        from wakfu_server.maps import ruel_hunt_npc

        account = self.store.register("red-makhar-owner", "isolated-password")["id"]
        character_id = self.store.create_character(account, "Makhar Owner")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, character_id)
        other_account = self.store.register("red-makhar-other", "isolated-password")[
            "id"
        ]
        other_id = self.store.create_character(other_account, "Other Owner")["id"]
        other_generation = self.store.begin_session(other_account)
        self.store.select_character(other_account, other_generation, other_id)

        document = next(
            value
            for value in source.registered_documents()
            if any(row["id"] == makhar.BINDING for row in value["bindings"])
        )
        definition = next(
            item for item in document["definitions"] if item["d"] == makhar.QUEST
        )
        revision = document["native_metadata_revision"]
        now_ms = int(self.store.now().timestamp() * 1000)
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,%s)",
                (revision, Jsonb({"fixture": "red-makhar"}), b"isolated source", 1),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions "
                "(revision,definition_id,data) VALUES(%s,%s,%s)",
                (revision, makhar.QUEST, Jsonb({"native": definition})),
            )
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s)",
                (
                    "reconstructed_ruel_hunt_v1",
                    Jsonb(
                        {
                            "enabled": True,
                            "schema": "reconstructed_ruel_hunt_v1",
                            "revision": revision,
                        }
                    ),
                ),
            )
            source.publish(db, document, revision)
            for identity in (character_id, other_id):
                db.execute(
                    "UPDATE characters SET level=65,map_id=%s,instance_id=0,x=%s,y=%s,z=%s "
                    "WHERE id=%s",
                    (
                        ruel_hunt_npc.MAP,
                        *ruel_hunt_npc.POSITION,
                        identity,
                    ),
                )
                db.execute(
                    "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                    (character_levels.XP_BY_LEVEL[65], identity),
                )
                state = storage.load_locked(db, identity)
                state.update(
                    running=[],
                    tracking=[],
                    completed=[ruel_hunt_npc.PREREQUISITE]
                    if hasattr(ruel_hunt_npc, "PREREQUISITE")
                    else [3974],
                    objectives=[],
                    completion_dates={"3974": now_ms - 86400000},
                )
                storage.store(db, identity, state)

            character = self.store.character(account, character_id, db)
            row = makhar._published(db)
            self.assertIsNotNone(row)
            session = SimpleNamespace(
                ruel_red_makhar=(character_id, account),
                node_id=4147,
                speaker_id=ruel_hunt_npc.ACTOR,
                authorize_speaker=lambda _speaker, _node: True,
            )
            self.assertTrue(
                makhar.offer(
                    db, storage.load_locked(db, character_id), character, now_ms
                )
            )
            makhar._accept(db, self.store, character, session, row)
            assigned = storage.load_locked(db, character_id)
            self.assertIn(makhar.QUEST, assigned["running"])
            self.assertTrue(makhar.assigned(db, character, source._source_digest(row)))

        groups = PersistentGroups(self.store)
        character = self.store.character(account, character_id)
        character.update(
            map_id=makhar.MAP,
            instance_id=0,
            x=makhar.POSITION[0],
            y=makhar.POSITION[1],
            z=makhar.POSITION[2],
        )
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s WHERE id=%s",
                (makhar.MAP, *makhar.POSITION, character_id),
            )
            result = makhar._track(db, self.store, groups, character, row)
        self.assertTrue(result["manual_attack"])
        target = result["target"]
        self.assertEqual((target["ref"], target["level"]), (makhar.TARGET, 65))
        group_key = (
            makhar.MAP,
            0,
            next(iter(groups.available(makhar.MAP, 0)))["key"][2],
        )
        owned_group = next(
            group
            for group in groups.available(makhar.MAP, 0)
            if group["key"] == group_key
        )
        with self.store.connection() as db:
            self.assertTrue(
                source.admit(db, character, owned_group["members"], group_key)
            )

        with self.store.connection() as db:
            with self.assertRaisesRegex(ValueError, "another character"):
                source.bind_fight(
                    db,
                    self.store,
                    self.store.character(other_account, other_id, db),
                    900001,
                    owned_group["members"],
                    group_key,
                    generation=other_generation,
                )

        # An ordinary positive-ID group with the same native breed has no owner receipt.
        ordinary = dict(target, id=990001)
        ordinary_key = (makhar.MAP, 0, 990002)
        with self.store.connection() as db:
            self.assertFalse(source.admit(db, character, [ordinary], ordinary_key))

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
                owned_group["members"],
                group_key,
                generation=generation,
            ),
        )
        original = owned_group["members"]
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
                target["id"]: SimpleNamespace(
                    id=target["id"], controlled=False, team=1, hp=0
                ),
            },
            events=[{"kind": "death", "actor_id": target["id"]}],
        )
        with self.store.connection() as db:
            db.execute(
                "UPDATE combat_groups SET status='defeated' "
                "WHERE map_id=%s AND instance_id=0 AND group_id=%s",
                (makhar.MAP, group_key[2]),
            )
            db.execute(
                "UPDATE combat_fights SET status='finished' WHERE id=%s", (fight_id,)
            )
            first = source.settle(db, self.store, character, fight, original)
            first_state = storage.load_locked(db, character_id)
            first_claims = db.execute(
                "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=%s ORDER BY reward_key",
                (character_id, makhar.QUEST),
            ).fetchall()
            self.assertIn(makhar.QUEST, first_state["completed"])
            self.assertIn(makhar.OBJECTIVE, first_state["objectives"])
            self.assertEqual(first_state["variables"]["693"], 1)
            self.assertEqual(
                [item["reward_key"] for item in first_claims], ["7060", "7099"]
            )
            self.assertTrue(all(item["delivered"] for item in first_claims))
            self.assertTrue(first)
            duplicate = source.settle(db, self.store, character, fight, original)
            self.assertEqual(duplicate, [])
            self.assertEqual(
                storage.load_locked(db, character_id)["variables"]["693"], 1
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM character_achievement_reward_outbox "
                    "WHERE character_id=%s AND achievement_id=%s",
                    (character_id, makhar.QUEST),
                ).fetchone()["n"],
                2,
            )
            ordinary_fight = SimpleNamespace(id=fight_id + 1)
            self.assertEqual(
                source.settle(db, self.store, character, ordinary_fight, [ordinary]),
                [],
            )

        reopened = self.reopen()
        next_generation = reopened.begin_session(account)
        selected = reopened.select_character(account, next_generation, character_id)
        with reopened.connection() as db:
            persisted = storage.load_locked(db, character_id)
            self.assertIn(makhar.QUEST, persisted["completed"])
            self.assertIn(makhar.OBJECTIVE, persisted["objectives"])
            self.assertEqual(persisted["variables"]["693"], 1)
            claims = db.execute(
                "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=%s ORDER BY reward_key",
                (character_id, makhar.QUEST),
            ).fetchall()
            self.assertEqual([item["reward_key"] for item in claims], ["7060", "7099"])
            self.assertTrue(all(item["delivered"] for item in claims))
        self.assertEqual(selected["id"], character_id)
