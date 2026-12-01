"""Archived Chef sessions and both dated native cooking occupations."""

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from struct import pack

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb

from wakfu_server import (
    craft_station,
    crafting,
    inventory_items,
    npc_world,
    seasonal_stuffing as chef,
)
from wakfu_server.achievements import storage
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity
from wakfu_server.profession_store import ensure_learned


FIXTURE = (
    Path(__file__).with_name("fixtures") / "native_seasonal_stuffing_definitions.json"
)
STOVE = 20329


class SeasonalStuffingPostgresTests(PostgresCase):
    def test_native_conversation_paid_exchange_and_dates_for_both_original_recipes(
        self,
    ):
        now = [datetime(2026, 10, 12, 10, tzinfo=timezone.utc).timestamp()]
        self.store.clock = lambda: now[0]
        account = self.store.register("seasonal-stuffing", "local-test-password")["id"]
        identity = self.store.create_character(account, "Stuffing Cook")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, identity)
        ensure_learned(self.store, account, generation, identity, [76])
        raw = FIXTURE.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,2)",
                (digest, Jsonb({"fixture": digest}), raw),
            )
            for definition in json.loads(raw):
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions "
                    "(revision,definition_id,data) VALUES(%s,%s,%s)",
                    (digest, definition["d"], Jsonb({"native": definition})),
                )
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s)",
                (chef.SETTING, Jsonb(True)),
            )
            db.execute(
                "UPDATE characters SET level=10,map_id=527,instance_id=0,x=24,y=-40,z=4 WHERE id=%s",
                (identity,),
            )
        catalog = craft_station.native_catalog()

        def character(db=None):
            return self.store.character(account, identity, db)

        def visible():
            with self.store.connection() as db:
                return [
                    row
                    for row in npc_world.load_scene(
                        db, 527, 0, character=character(db), store=self.store
                    )
                    if row["actor_id"] == chef.ACTOR
                ]

        def owned(reference):
            return complete_owned_item_quantity(character(), (reference,))

        def grant(reference, quantity):
            current = character()
            bag = current["inventory_containers"][0]
            occupied = {
                row["slot"]
                for row in current["inventory_items"]
                if row["container"] == bag["uid"]
            }
            inventory_items.grant(
                self.store,
                account,
                generation,
                identity,
                reference=reference,
                quantity=quantity,
                container=bag["uid"],
                slot=next(i for i in range(bag["capacity"]) if i not in occupied),
                allowed_references={reference},
            )

        def start(recipe_id, quantity=1):
            station = craft_station.resolve_current(character(), STOVE)
            return crafting.begin(
                self.store,
                catalog,
                account,
                generation,
                identity,
                12231,
                pack(">qii", STOVE, recipe_id, quantity),
                station=station,
            )

        self.assertFalse(visible())
        with self.assertRaisesRegex(ValueError, "recipe is closed"):
            start(8113)
        for index, event in enumerate(chef.EVENTS, 1):
            month, day = (10, 12) if event.quest == 739 else (11, 26)
            now[0] = datetime(
                2026, month, day, 10, 0, 1, tzinfo=timezone.utc
            ).timestamp()
            generation = self.store.begin_session(account)
            self.store.select_character(account, generation, identity)
            self.assertEqual(len(visible()), 1)
            with self.assertRaisesRegex(ValueError, "Get the hunk"):
                start(event.recipe)
            with self.store.connection() as db:
                other = next(
                    candidate for candidate in chef.EVENTS if candidate != event
                )
                session, packets = chef.begin(db, self.store, character(db), generation)
                self.assertEqual(session.node_id, chef.ROOT)
                self.assertTrue(packets)
                chef.choose(
                    db, self.store, character(db), generation, session, chef.ROOT, 11150
                )
                chef.choose(
                    db, self.store, character(db), generation, session, 1931, 4149
                )
                with self.assertRaises(ValueError):
                    chef.choose(
                        db,
                        self.store,
                        character(db),
                        generation,
                        session,
                        1932,
                        other.reply,
                    )
                chef.choose(
                    db,
                    self.store,
                    character(db),
                    generation,
                    session,
                    1932,
                    event.reply,
                )
            self.assertEqual(owned(chef.HUNK), 1)
            with self.store.connection() as db:
                with self.assertRaisesRegex(ValueError, "Bring two Gobball Skins"):
                    chef.exchange(db, self.store, character(db))
            with self.assertRaisesRegex(ValueError, "Insufficient unprotected"):
                start(event.recipe)
            for reference, quantity in chef.EXCHANGE:
                grant(reference, quantity)
            with self.store.connection() as db:
                self.assertTrue(chef.exchange(db, self.store, character(db)))
            with self.store.connection() as db:
                with self.assertRaisesRegex(ValueError, "already traded"):
                    chef.exchange(db, self.store, character(db))
            self.assertTrue(
                all(owned(reference) == 0 for reference, _ in chef.EXCHANGE)
            )
            ingredients = catalog.recipes[event.recipe]["ingredients"]
            self.assertEqual(
                {item["item_id"]: owned(item["item_id"]) for item in ingredients},
                {item["item_id"]: item["quantity"] for item in ingredients},
            )
            with self.assertRaisesRegex(ValueError, "one dish"):
                start(event.recipe, 2)
            with self.assertRaisesRegex(ValueError, "recipe is closed"):
                start(other.recipe)
            started = start(event.recipe)
            now[0] += started["duration_ms"] / 1000 + 0.01
            station = craft_station.resolve_current(character(), STOVE)
            result = crafting.complete(
                self.store,
                catalog,
                account,
                generation,
                identity,
                started["token"],
                started["version"],
                bytes.fromhex("020008"),
                station=station,
            )
            self.assertFalse(result["replay"])
            self.assertTrue(
                crafting.complete(
                    self.store,
                    catalog,
                    account,
                    generation,
                    identity,
                    started["token"],
                    result["version"],
                    bytes.fromhex("020008"),
                    station=station,
                )["replay"]
            )
            self.assertEqual(owned(chef.DISH), index)
            self.assertTrue(all(owned(item["item_id"]) == 0 for item in ingredients))
            self.assertFalse(visible())
            with self.store.connection() as db:
                progress = storage.load_locked(db, identity)
                self.assertIn(event.quest, progress["completed"])
                self.assertTrue(set(event.objectives) <= set(progress["objectives"]))

        self.store.select_character(
            account, self.store.begin_session(account), identity
        )
        self.assertEqual(owned(14168), 8)
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id IN (739,740)",
                (identity,),
            ).fetchall()
            self.assertEqual(
                Counter(row["reward_key"] for row in rows),
                Counter(map(str, range(1029, 1033))),
            )
            self.assertTrue(all(row["delivered_at"] for row in rows))
