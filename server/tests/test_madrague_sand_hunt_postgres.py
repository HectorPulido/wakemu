"""Isolated seasonal Bilbiza source, ownership, and normal reward regression."""

from datetime import datetime, timezone
from types import SimpleNamespace

from psycopg.types.json import Jsonb
from postgres_case import PostgresCase
from wakfu_server import combat_drop_delivery, combat_drops
from wakfu_server.combat_group_store import PersistentGroups
from wakfu_server.achievements import madrague_dialogue, madrague_sand_hunt as hunt
from wakfu_server.achievements import (
    recurring_turnin,
    source_quest_encounters as source,
    storage,
)


class MadragueSandHuntPostgresTests(PostgresCase):
    def test_current_owner_can_repeat_native_sand_hunts_and_expired_fine_is_hidden(
        self,
    ):
        profile = next(
            document
            for document in source.registered_documents()
            if any(row["id"] in hunt.BY_BINDING for row in document["bindings"])
        )
        revision = profile["native_metadata_revision"]
        definitions = {row["d"]: row for row in profile["definitions"]}
        account = self.store.register("sand-owner", "isolated-password")["id"]
        owner = self.store.create_character(account, "Sand Owner")["id"]
        other_account = self.store.register("sand-visitor", "isolated-password")["id"]
        visitor = self.store.create_character(other_account, "Sand Visitor")
        groups = PersistentGroups(self.store)
        clock = [datetime(2027, 8, 1, 12, tzinfo=timezone.utc).timestamp()]
        self.store.clock = lambda: clock[0]

        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases(revision,source_sha256,"
                "source_export,definition_count) VALUES(%s,'{}',%s,2)",
                (revision, b"isolated-bilbiza"),
            )
            for quest, definition in definitions.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                    "VALUES(%s,%s,%s)",
                    (revision, quest, Jsonb({"native": definition})),
                )
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s,level=40 "
                "WHERE id=%s",
                (hunt.MAP, *hunt.POSITION, owner),
            )
            character = self.store.character(account, owner, db)
            state = storage.load_locked(db, owner)
            state["active"] = sorted(set(state["active"]) | set(definitions))
            state["completed"] = [2901, 2913]
            storage.store(db, owner, state)
            with self.assertRaisesRegex(ValueError, "temporarily unavailable"):
                hunt.start(db, self.store, groups, character, "fine")
            self.assertEqual(
                source.publish(db, profile, revision), {"quests": 2, "sources": 2}
            )
            with self.assertRaisesRegex(ValueError, "request active"):
                hunt.start(db, self.store, groups, character, "fine")
            for definition in definitions.values():
                self.assertTrue(
                    recurring_turnin.accept(
                        db, self.store, character, definition, madrague_dialogue.CYCLE
                    )
                )
            inventory_before = character["inventory_items"]
            fine = hunt.start(db, self.store, groups, character, "fine")

        with self.store.connection() as db:
            self.assertEqual(
                hunt.start(db, self.store, groups, character, "fine"), fine
            )
            black = hunt.start(db, self.store, groups, character, "black")
            self.assertNotEqual(black["target"]["id"], fine["target"]["id"])
            self.assertEqual(
                self.store.character(account, owner, db)["inventory_items"],
                inventory_before,
            )

        available = groups.available(hunt.MAP, 0)
        self.assertEqual(len(available), 2)
        with self.store.connection() as db:
            self.assertEqual(source.visible_groups(db, available, owner), available)
            self.assertEqual(source.visible_groups(db, available, visitor["id"]), [])
        clock[0] += 86400
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        self.assertEqual(
            [group["members"][0]["ref"] for group in groups.available(hunt.MAP, 0)],
            [4022],
        )
        with self.store.connection() as db:
            fine_group = next(
                group for group in available if group["members"][0]["ref"] == 4018
            )
            with self.assertRaisesRegex(ValueError, "active objective"):
                source.bind_fight(
                    db,
                    self.store,
                    character,
                    91001,
                    fine_group["members"],
                    fine_group["key"],
                )
            recurring_turnin.accept(
                db, self.store, character, definitions[2898], madrague_dialogue.CYCLE
            )
            new_fine = hunt.start(db, self.store, groups, character, "fine")
            self.assertNotEqual(new_fine["target"]["id"], fine["target"]["id"])

        for group in groups.available(hunt.MAP, 0):
            members = group["members"]
            ref = members[0]["ref"]
            reference, objective = (20413, 5901) if ref == 4018 else (20414, 5906)
            with self.store.connection() as db:
                with self.assertRaisesRegex(ValueError, "another character"):
                    source.admit(db, visitor, members, group["key"])
                self.assertTrue(source.admit(db, character, members, group["key"]))
                self.assertTrue(
                    source.solo_source_group(db, character, members, group["key"])
                )
                fight_id = db.execute(
                    "INSERT INTO combat_fights(status) VALUES('finished') RETURNING id"
                ).fetchone()["id"]
                db.execute(
                    "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) "
                    "VALUES(%s,%s,%s,0)",
                    (fight_id, owner, account),
                )
                db.execute(
                    "INSERT INTO fight_rewards(generation,fight_id,character_id,account_id,xp,kamas,"
                    "created_at,start_xp,end_xp,start_level,end_level) "
                    "VALUES(%s,%s,%s,%s,0,0,CURRENT_TIMESTAMP,0,0,40,40)",
                    (generation, fight_id, owner, account),
                )
                source.bind_fight(
                    db, self.store, character, fight_id, members, group["key"]
                )

            lease, originals = groups.claim(group["key"], generation, fight_id)
            fight = SimpleNamespace(
                id=fight_id,
                phase="finished",
                winner=0,
                actors={
                    owner: SimpleNamespace(controlled=True, team=0, owner_id=account),
                    **{
                        member["id"]: SimpleNamespace(hp=0, team=1, controlled=False)
                        for member in originals
                    },
                },
                events=[
                    dict(kind="death", actor_id=member["id"]) for member in originals
                ],
            )
            with self.store.connection() as db:
                self.assertTrue(groups.finish(lease, defeated=True, db=db))
                self.assertFalse(
                    source.settle(db, self.store, character, fight, originals)
                )
                self.assertNotIn(
                    objective, storage.load_locked(db, owner)["objectives"]
                )
                args = dict(
                    account_id=account,
                    generation=generation,
                    character_id=owner,
                    fight_id=fight_id,
                    prospecting_bonus=0,
                    can_loot=True,
                    fight_context={},
                    monsters=[
                        dict(actor_id=member["id"], reference=member["ref"])
                        for member in originals
                    ],
                )
                earned = combat_drops.resolve(
                    self.store, db, **args, rng=lambda upper: upper - 1
                )
                replay = combat_drops.resolve(
                    self.store, db, **args, rng=lambda upper: 0
                )
                self.assertTrue(replay.replayed)
                self.assertCountEqual(replay.decisions, earned.decisions)
                combat_drop_delivery.apply(self.store, db, earned)
                combat_drop_delivery.apply(self.store, db, replay)
                received = db.execute(
                    "SELECT sum(awarded_quantity) AS quantity,count(*) AS receipts "
                    "FROM fight_drop_delivery_receipts "
                    "WHERE fight_id=%s AND character_id=%s AND item_reference=%s",
                    (fight_id, owner, reference),
                ).fetchone()
                self.assertEqual(received, {"quantity": 1, "receipts": 1})
                decisions = [
                    (
                        drop.monster_reference,
                        float(drop.base_probability),
                        drop.success,
                        drop.quantity,
                    )
                    for drop in earned.decisions
                    if drop.item_reference == reference
                ]
                if ref == 4018:
                    self.assertEqual(
                        decisions,
                        [
                            (4018, 0.4, False, None),
                            (4019, 0.4, False, None),
                            (4020, 0.4, False, None),
                            (4021, 1.0, True, 1),
                        ],
                    )
                else:
                    self.assertEqual(decisions, [(4022, 1.0, True, 1)])

        with self.store.connection() as db:
            self.assertNotEqual(
                hunt.start(db, self.store, groups, character, "fine")["target"]["id"],
                new_fine["target"]["id"],
            )
        clock[0] = datetime(2027, 8, 31, 10, tzinfo=timezone.utc).timestamp()
        self.assertEqual(groups.available(hunt.MAP, 0), [])
        with self.store.connection() as db:
            with self.assertRaisesRegex(ValueError, "request active"):
                hunt.start(db, self.store, groups, character, "black")
