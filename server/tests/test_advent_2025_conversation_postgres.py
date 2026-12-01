"""Exercise the installed Advent dialogue, historical calendar and item settlement."""

from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import struct

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb

from tools.compile_advent_2025_conversation import ACTION, ACTOR, QUESTS, REFERENCE
from wakfu_server import inventory_items, quest_npc
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity
from wakfu_server.achievements import storage


CONTRACT = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/maps/native_quest_conversation_contracts.json"
)


class Advent2025ConversationPostgresTests(PostgresCase):
    def test_historical_chain_requires_each_actual_native_payment_and_pays_once(self):
        document = json.loads(CONTRACT.read_bytes())
        definitions = [row for row in document["definitions"] if row["d"] in QUESTS]
        bindings = [row for row in document["bindings"] if row["quest_id"] in QUESTS]
        payments = {
            row["choice_id"]: (row["item_reference"], row["quantity"])
            for row in document["turnins"]
            if row["reference_id"] == REFERENCE
        }
        rewards = Counter()
        for definition in definitions:
            for reward in definition["cjK"]:
                self.assertEqual(reward["aeV"], 5)
                reference, quantity = reward["ckl"]
                rewards[reference] += quantity
        self.assertEqual((len(definitions), len(bindings), len(payments)), (24, 27, 27))

        self.store.clock = lambda: datetime(
            2025, 12, 1, tzinfo=timezone.utc
        ).timestamp()
        account = self.store.register("advent-historic", "isolated-advent-password")[
            "id"
        ]
        identity = self.store.create_character(account, "Advent Historical")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, identity)

        native = json.dumps(definitions).encode()
        digest = hashlib.sha256(native).hexdigest()
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (digest, Jsonb({"fixture": digest}), native, len(definitions)),
            )
            for definition in definitions:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions"
                    "(revision,definition_id,data) VALUES(%s,%s,%s)",
                    (digest, definition["d"], Jsonb({"native": definition})),
                )
            db.execute(
                "UPDATE characters SET level=24,map_id=337,instance_id=0,x=52,y=-125,z=0 WHERE id=%s",
                (identity,),
            )
            quest_npc.install(db, document, actor_ids={ACTOR})
            publication = quest_npc.publication(db)
            row = dict(
                db.execute(
                    "SELECT * FROM world_dialogue_npcs WHERE actor_id=%s", (ACTOR,)
                ).fetchone(),
                _quest_publication=publication,
            )

        def owner():
            return self.store.character(account, identity)

        def quantity(reference):
            return complete_owned_item_quantity(owner(), (reference,))

        def grant(reference, amount):
            character = owner()
            occupied = {
                (item["container"], item["slot"])
                for item in character["inventory_items"]
            }
            container, slot = next(
                (bag["uid"], slot)
                for bag in character["inventory_containers"]
                for slot in range(bag["capacity"])
                if (bag["uid"], slot) not in occupied
            )
            inventory_items.grant(
                self.store,
                account,
                generation,
                identity,
                reference=reference,
                quantity=amount,
                container=container,
                slot=slot,
                allowed_references={reference},
            )

        def at(date):
            nonlocal generation
            self.store.clock = lambda: date.timestamp()
            generation = self.store.begin_session(account)
            self.store.select_character(account, generation, identity)

        def open_calendar():
            session, _ = quest_npc.begin(
                self.store,
                account,
                generation,
                owner(),
                ACTOR,
                ACTION,
                character_provider=owner,
                rows_provider=lambda: [row],
            )
            return session

        def choose(session, node, choice):
            return quest_npc.choose(
                self.store,
                account,
                generation,
                owner(),
                session,
                struct.pack(">ii", node, choice),
            )

        def state():
            with self.store.connection() as db:
                return storage.load_locked(db, identity)

        with self.assertRaisesRegex(ValueError, "Personal quest offer is unavailable"):
            open_calendar()
        at(datetime(2025, 12, 1, 0, 0, 1, tzinfo=timezone.utc))
        with self.assertRaisesRegex(ValueError, "Personal quest offer is unavailable"):
            open_calendar()
        with self.store.connection() as db:
            db.execute("UPDATE characters SET level=25 WHERE id=%s", (identity,))
        grant(2504, 49)
        session = open_calendar()
        self.assertEqual(session.node_id, 6265)
        with self.assertRaises(ValueError):
            choose(session, 6265, 14011)
        self.assertEqual(quantity(2504), 49)
        self.assertNotIn(5323, state()["completed"])
        grant(2504, 1)
        choose(open_calendar(), 6265, 14011)
        self.assertEqual(quantity(2504), 0)
        self.assertIn(5323, state()["completed"])
        self.assertEqual(open_calendar().node_id, 6263)
        self.assertNotIn(5349, state()["running"])

        at(datetime(2026, 1, 10, 23, 59, 59, tzinfo=timezone.utc))
        for quest in QUESTS[1:]:
            delivery = [row for row in bindings if row["quest_id"] == quest]
            for index, binding in enumerate(delivery, 1):
                choice = binding["choice_id"]
                reference, amount = payments[choice]
                before = quantity(reference)
                grant(reference, amount)
                session = open_calendar()
                self.assertEqual(session.node_id, 6263)
                choose(session, 6263, choice)
                self.assertIn(binding["objective_id"], state()["objectives"])
                self.assertEqual(quest in state()["completed"], index == len(delivery))
                with self.assertRaises(ValueError):
                    choose(session, 6263, choice)
                self.assertEqual(quantity(reference), before)

        at(datetime(2026, 1, 11, tzinfo=timezone.utc))
        with self.assertRaisesRegex(ValueError, "Personal quest offer is unavailable"):
            open_calendar()
        self.assertTrue(set(QUESTS).issubset(state()["completed"]))
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT achievement_id, delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=ANY(%s)",
                (identity, list(QUESTS)),
            ).fetchall()
        self.assertEqual(
            Counter(row["achievement_id"] for row in rows),
            Counter(
                {definition["d"]: len(definition["cjK"]) for definition in definitions}
            ),
        )
        self.assertTrue(all(row["delivered_at"] for row in rows))
        for reference, amount in rewards.items():
            self.assertEqual(quantity(reference), amount)
