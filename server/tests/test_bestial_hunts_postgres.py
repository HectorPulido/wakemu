"""Verify archived hunts with ordinary durable group settlement in an isolated DB."""

from collections import Counter
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from wakfu_server import bestial_dialogue, monsters, native_catalog
from wakfu_server.achievements import bestial_hunts as hunts
from wakfu_server.achievements import combat_adapter, lifecycle, storage
from wakfu_server.combat import fight_store
from wakfu_server.combat.combat_group_store import PersistentGroups
from wakfu_server.objectives import environmental_gameplay

# One original breed, level and XYZ from the installed public groups in each
# reviewed habitat. Group IDs and fight outcomes belong to this fixture.
PUBLIC_MEMBERS = (
    (2, 4, -216, -77, 0),
    (90, 22, 62, -94, 10),
    (4756, 40, 96, 98, 0),
    (4401, 63, 40, -110, -78),
    (4268, 63, 30, -179, 0),
    (4237, 55, -6, -3, 10),
    (4750, 61, 41, 55, -60),
    (1787, 70, -17, 16, -2),
    (3702, 78, -165, -65, 0),
    (4872, 80, -51, 66, -50),
    (4760, 66, -9, 78, -80),
    (5112, 74, 105, -19, 0),
    (2359, 98, 38, 15, 0),
    (2366, 100, 29, -126, 36),
    (4889, 125, 26, 85, -40),
    (4221, 130, -187, 28, 0),
    (2552, 134, 0, -51, 8),
    (5548, 124, -323, -198, 28),
    (4352, 183, 42, 52, -80),
    (5132, 183, 110, 170, -40),
    (4328, 198, 74, -97, 50),
    (4210, 190, 23, -70, -22),
    (5049, 188, -98, -129, -70),
    (5185, 209, 121, -109, 0),
    (5169, 205, -53, -114, 0),
    (5242, 213, -223, 15, -80),
    (5248, 213, -25, -6, 19),
    (5391, 218, 71, -30, -12),
    (5639, 243, -6, 27, 0),
    (5633, 243, -118, -55, 12),
    (5625, 239, -55, -147, 0),
)


class BestialHuntsPostgresTests(PostgresCase):
    def install_native_hunt_fixture(self):
        with native_catalog._database().connection() as native:
            release = native.execute(
                "SELECT revision FROM native_quest_metadata_releases "
                "ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(release, "The read-only native catalog is missing")
            revision = release["revision"]
            publication = dict(policy=hunts.POLICY, revision=revision)
            rows = native.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND (definition_id=5512 OR definition_id BETWEEN 5514 AND 5544)",
                (revision,),
            ).fetchall()
        self.assertEqual(
            {row["definition_id"] for row in rows}, {5512, *range(5514, 5545)}
        )
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": "read-only Bestial definitions"}),
                    b"detached source",
                    len(rows),
                ),
            )
            for row in rows:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,%s,%s)",
                    (revision, row["definition_id"], Jsonb(row["data"])),
                )
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s)",
                (hunts.SETTING, Jsonb(publication)),
            )
        return revision

    def test_all_current_calendar_hunts_settle_and_remain_after_reselection(self):
        revision = self.install_native_hunt_fixture()
        historical_time = [hunts.FIRST_MS + 60000]
        self.store.clock = lambda: historical_time[0] / 1000
        # Storage evaluates active flags independently from the Store clock.
        # Only the detached lifecycle module uses the historical fixture time.
        self.enterContext(
            patch.object(
                lifecycle,
                "time",
                SimpleNamespace(time_ns=lambda: historical_time[0] * 1_000_000),
            )
        )
        account = self.store.register("bestial-hunt-owner", "isolated-password")["id"]
        owner = self.store.create_character(account, "Habitats Hunter")["id"]
        with self.store.connection() as db:
            db.execute("UPDATE characters SET level=10 WHERE id=%s", (owner,))
            journal = storage.load_locked(db, owner)
            # This test owns hunts only. Pascal's earned 5511 introduction is
            # the explicit starting checkpoint and is covered separately.
            journal["objectives"].append(11403)
            storage.store(db, owner, journal)
        groups = PersistentGroups(self.store)
        reopened = self.reopen()
        reopened.clock = self.store.clock
        pascal = bestial_dialogue.LOCAL[bestial_dialogue.PASCAL]
        for index, ((family, map_id, regions), (ref, level, x, y, z)) in enumerate(
            zip(hunts.HABITATS, PUBLIC_MEMBERS, strict=True)
        ):
            historical_time[0] = hunts.FIRST_MS + 60000 + index * hunts.PERIOD * 1000
            quest_id, cycle = hunts.selected(historical_time[0])
            self.assertEqual(quest_id, 5514 + index)
            objective = 11414 + index
            generation = self.store.begin_session(account)
            self.store.select_character(account, generation, owner)
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET map_id=527,x=27,y=-37,z=4 WHERE id=%s",
                    (owner,),
                )
                character = self.store.character(account, owner, db)
                session, _ = bestial_dialogue._session(
                    lambda: character,
                    pascal,
                    pascal["actor_id"],
                    1391,
                    6874,
                    (owner, account, generation),
                    {(6874, 14898): None},
                )
                self.assertTrue(
                    hunts.accept(
                        db,
                        self.store,
                        account,
                        generation,
                        owner,
                        session,
                        action_id=1391,
                        node_id=6874,
                        choice_id=14898,
                    )
                )
                self.assertEqual(
                    hunts.accept(
                        db,
                        self.store,
                        account,
                        generation,
                        owner,
                        session,
                        action_id=1391,
                        node_id=6874,
                        choice_id=14898,
                    ),
                    [],
                )
                db.execute(
                    "UPDATE characters SET map_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
                    (map_id, x, y, z, owner),
                )
                character = self.store.character(account, owner, db)
            self.assertEqual(monsters.reference(ref)["family_id"], family)
            self.assertIn(
                environmental_gameplay.admission_origin(character)["region_id"], regions
            )
            actor = monsters.owned_instance(
                ref,
                level,
                -(1125899899980000 + index),
                map_id=map_id,
                x=x,
                y=y,
                z=z,
            )
            group_key = groups.register(map_id, 0, -actor["id"], (actor,))
            historical_time[0] += 1000

            def set_fixture_fight_time(db, fight_id):
                db.execute(
                    "UPDATE combat_fights SET created_at=%s WHERE id=%s",
                    (self.store.now(), fight_id),
                )

            fight_id = fight_store.create(
                self.store,
                account,
                generation,
                owner,
                on_created=set_fixture_fight_time,
            )
            lease, original = groups.claim(group_key, generation, fight_id)
            shared = SimpleNamespace(
                map_id=map_id,
                instance_id=0,
                group_lease=lease,
                join_context={
                    "environmental_admission_origins": {
                        account: environmental_gameplay.admission_origin(character),
                    }
                },
            )
            scene = environmental_gameplay.scene_from_admission(shared)
            participants = [dict(account_id=account, character_id=owner)]
            fight = SimpleNamespace(
                id=fight_id,
                phase="finished",
                winner=0,
                actors={
                    owner: SimpleNamespace(
                        controlled=True, owner_id=account, team=0, hp=1
                    ),
                    actor["id"]: SimpleNamespace(controlled=False, team=1, hp=0),
                },
                events=[{"kind": "death", "actor_id": actor["id"]}],
            )
            with self.store.connection() as db:
                self.assertTrue(groups.finish(lease, defeated=True, db=db))
                fight_store.finish(self.store, db, account, generation, owner, fight_id)
                combat_adapter.settle_participants(
                    db,
                    self.store,
                    fight,
                    participants,
                    original,
                    environmental_scene=scene,
                )
                journal = storage.load_locked(db, owner)
                self.assertIn(quest_id, journal["completed"], quest_id)
                self.assertIn(objective, journal["objectives"], quest_id)
                self.assertNotIn(quest_id - 1, journal["completed"], quest_id)
                combat_adapter.settle_participants(
                    db,
                    self.store,
                    fight,
                    participants,
                    original,
                    environmental_scene=scene,
                )
                self.assertEqual(storage.load_locked(db, owner), journal)

            next_generation = reopened.begin_session(account)
            selected = reopened.select_character(account, next_generation, owner)
            self.assertEqual((selected["map_id"], selected["instance_id"]), (map_id, 0))
            with reopened.connection() as db:
                self.assertEqual(storage.load_locked(db, owner), journal)
                period = hunts._period(db, owner)
                self.assertEqual(
                    (period["definition_id"], period["cycle_index"]), (quest_id, cycle)
                )
                self.assertIsNotNone(period["completed_at_ms"])
                fact = hunts._fact(quest_id, cycle)
                hunts._acceptance(db, owner, fact)
                win = db.execute(
                    "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                    (owner, f"local-bestial-hunt:{cycle}:win"),
                ).fetchone()["payload"]
                self.assertEqual(
                    (win["fight_id"], win["original_actor_ids"]),
                    (fight_id, [actor["id"]]),
                )
                reward = db.execute(
                    "SELECT reward_key,cycle_key,payload,delivered_at FROM character_achievement_reward_outbox "
                    "WHERE character_id=%s AND achievement_id=%s",
                    (owner, quest_id),
                ).fetchone()
                self.assertEqual(
                    (reward["reward_key"], reward["cycle_key"]),
                    (str(10291 + index), f"cycle:{cycle}"),
                )
                self.assertEqual(
                    reward["payload"],
                    hunts._definition(db, quest_id, revision)["cjK"][0],
                )
                self.assertIsNotNone(reward["delivered_at"])
        with reopened.connection() as db:
            retained = db.execute(
                "SELECT achievement_id,payload FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id BETWEEN 5514 AND 5544 "
                "AND delivered_at IS NOT NULL",
                (owner,),
            ).fetchall()
            self.assertEqual(
                Counter(row["achievement_id"] for row in retained),
                Counter(range(5514, 5545)),
            )
            quantity = db.execute(
                "SELECT COALESCE(sum(quantity),0) AS quantity FROM inventory_items "
                "WHERE character_id=%s AND reference=%s",
                (owner, 32580),
            ).fetchone()["quantity"]
            self.assertEqual(quantity, 310)
