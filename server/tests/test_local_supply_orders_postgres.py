"""Verify one owned supply order against an isolated PostgreSQL schema."""

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server.achievements import lifecycle, rewards, storage
from wakfu_server.objectives import local_supply_orders as supply


class LocalSupplyOrderPostgresTests(PostgresCase):
    def test_tier_36_requires_explicit_setting_owner_level_and_pays_once(self):
        from wakfu_server.character_levels import XP_BY_LEVEL
        from wakfu_server.combat_inventory_date_conditions import (
            complete_owned_item_quantity,
        )
        from wakfu_server.storage.native_catalog import _database

        document = supply.profile("astrub")
        order = next(row for row in document["orders"] if row["quest_id"] == 1326)
        self.assertEqual(
            (order["minimum_level"], order["item_reference"], order["item_quantity"]),
            (36, 7359, 10),
        )
        with _database().connection() as source:
            source.execute("SET TRANSACTION READ ONLY")
            definition = lifecycle._native(source, (1326,))[1326]

        owner_account = self.store.register("supply-tier36-owner", "isolated-password")[
            "id"
        ]
        owner_character = self.store.create_character(owner_account, "Supply Owner")[
            "id"
        ]
        owner_generation = self.store.begin_session(owner_account)
        self.store.select_character(owner_account, owner_generation, owner_character)
        low_account = self.store.register("supply-tier36-low", "isolated-password")[
            "id"
        ]
        low_character = self.store.create_character(low_account, "Supply Low")["id"]
        low_generation = self.store.begin_session(low_account)
        self.store.select_character(low_account, low_generation, low_character)
        actor = document["actor"]

        with self.store.connection() as db:
            revision = "c" * 64
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": "supply-tier36"}),
                    b"isolated definition",
                    1,
                ),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                "VALUES (%s,%s,%s)",
                (revision, 1326, Jsonb({"native": definition})),
            )
            db.execute(
                "INSERT INTO settings(name,value) VALUES (%s,%s)",
                (supply.SETTING, Jsonb({"astrub": True})),
            )
            for account_id, character_id, level in (
                (owner_account, owner_character, 36),
                (low_account, low_character, 35),
            ):
                db.execute(
                    "UPDATE characters SET level=%s,map_id=%s,instance_id=0,x=%s,y=%s,z=%s "
                    "WHERE id=%s",
                    (
                        level,
                        actor["map_id"],
                        actor["x"],
                        actor["y"] - 1,
                        actor["z"],
                        character_id,
                    ),
                )
                db.execute(
                    "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                    (XP_BY_LEVEL[level], character_id),
                )
                self.assertFalse(
                    self.store.character(account_id, character_id, db)[
                        "account_is_admin"
                    ]
                )
            owner = self.store.character(owner_account, owner_character, db)
            rewards._item(db, self.store, owner, 7359, 12)

        def perform(account_id, generation, character_id, command):
            character = self.store.character(account_id, character_id)
            return supply.receive(
                self.store,
                account_id,
                generation,
                character,
                command,
                loaded=True,
                blocked=False,
            )

        with self.assertRaisesRegex(ValueError, "not offered"):
            perform(
                owner_account,
                owner_generation,
                owner_character,
                "!supplies astrub accept 1326",
            )
        with self.store.connection() as db:
            db.execute(
                "UPDATE settings SET value=%s WHERE name=%s",
                (Jsonb({"astrub": True, "astrub_tiers": [36]}), supply.SETTING),
            )
        with self.assertRaisesRegex(ValueError, "real level 36"):
            perform(
                low_account,
                low_generation,
                low_character,
                "!supplies astrub accept 1326",
            )
        with self.assertRaises(ValueError):
            perform(
                low_account,
                low_generation,
                owner_character,
                "!supplies astrub accept 1326",
            )

        self.assertIn(
            "Accepted",
            perform(
                owner_account,
                owner_generation,
                owner_character,
                "!supplies astrub accept 1326",
            )[1][0],
        )
        command = "!supplies astrub deliver 1326"
        self.assertIn(
            "Delivered",
            perform(owner_account, owner_generation, owner_character, command)[1][0],
        )
        self.assertEqual(
            perform(owner_account, owner_generation, owner_character, command)[0], []
        )

        reopened = self.reopen()
        generation = reopened.begin_session(owner_account)
        selected = reopened.select_character(owner_account, generation, owner_character)
        self.assertEqual(complete_owned_item_quantity(selected, (7359,)), 2)
        with reopened.connection() as db:
            state = storage.load_locked(db, owner_character)
            self.assertIn(1326, state["completed"])
            self.assertIn(2445, state["objectives"])
            paid = db.execute(
                "SELECT reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=1326 ORDER BY reward_key",
                (owner_character,),
            ).fetchall()
            expected = [str(reward["d"]) for reward in definition["cjK"]]
            self.assertCountEqual([row["reward_key"] for row in paid], expected)
            self.assertTrue(all(row["delivered_at"] is not None for row in paid))

    def test_selected_owners_exact_debit_single_outbox_and_archived_route(self):
        from wakfu_server import npc_dialogue
        from wakfu_server.character_levels import XP_BY_LEVEL
        from wakfu_server.combat_inventory_date_conditions import (
            complete_owned_item_quantity,
        )
        from wakfu_server.storage.native_catalog import _database

        profile = supply.profile("astrub")
        identities = [row["quest_id"] for row in profile["orders"]]
        with _database().connection() as source:
            source.execute("SET TRANSACTION READ ONLY")
            definitions = lifecycle._native(source, identities)
        nodes = npc_dialogue.catalog()["node_index"]
        for order in profile["orders"]:
            identity = order["quest_id"]
            archived = {
                row["id"]: row for row in nodes[order["archived_node"]]["choices"]
            }
            supply._definition(definitions[identity], order, profile["minimum_level"])
            offer = archived[order["archived_offer_choice"]]["criteria"]
            payment = archived[order["archived_delivery_choice"]]["criteria"]
            self.assertTrue(
                offer.endswith("and False") and payment.endswith("and False")
            )
            self.assertIn(f"CanResetAchievement({identity})", offer)
            self.assertIn(f"IsAchievementRunning({identity})", payment)
            self.assertIn(
                f'GetItemQuantity({order["item_reference"]}) >= {order["item_quantity"]}',
                payment,
            )

        accounts, selections = [], []
        actor = profile["actor"]
        for label in ("Owner", "Neighbor"):
            account_id = self.store.register(
                f"supply-{label.lower()}", "isolated-password"
            )["id"]
            character_id = self.store.create_character(account_id, f"Supply {label}")[
                "id"
            ]
            generation = self.store.begin_session(account_id)
            self.store.select_character(account_id, generation, character_id)
            accounts.append(account_id)
            selections.append((account_id, generation, character_id))
        with self.store.connection() as db:
            revision = "b" * 64
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": "local-supply-orders"}),
                    b"isolated exact definitions",
                    len(definitions),
                ),
            )
            for identity, definition in definitions.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES (%s,%s,%s)",
                    (revision, identity, Jsonb({"native": definition})),
                )
            db.execute(
                "INSERT INTO settings(name,value) VALUES (%s,%s)",
                (supply.SETTING, Jsonb({"astrub": True})),
            )
            for account_id, _, character_id in selections:
                db.execute(
                    "UPDATE characters SET level=21,map_id=%s,instance_id=0,x=%s,y=%s,z=%s WHERE id=%s",
                    (
                        actor["map_id"],
                        actor["x"],
                        actor["y"] - 1,
                        actor["z"],
                        character_id,
                    ),
                )
                db.execute(
                    "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                    (XP_BY_LEVEL[21], character_id),
                )
                owner = self.store.character(account_id, character_id, db)
                self.assertFalse(owner["account_is_admin"])
                rewards._item(
                    db, self.store, owner, 2702, 9 if account_id == accounts[0] else 12
                )

        primary, neighbor = selections
        accept = "!supplies astrub accept 2967"
        pay = "!supplies astrub deliver 2967"

        def perform(selection, action):
            account_id, generation, character_id = selection
            return supply.receive(
                self.store,
                account_id,
                generation,
                self.store.character(account_id, character_id),
                action,
                loaded=True,
                blocked=False,
            )

        self.assertIn("Accepted", perform(primary, accept)[1][0])
        self.assertIn("available", perform(neighbor, pay)[1][0])
        with self.assertRaises(ValueError):
            perform((primary[0], neighbor[1], primary[2]), pay)
        with self.assertRaises(ValueError):
            perform(primary, pay)
        with self.store.connection() as db:
            owner = self.store.character(primary[0], primary[2], db)
            self.assertEqual(
                sum(
                    row["quantity"]
                    for row in owner["inventory_items"]
                    if row["reference"] == 2702
                ),
                9,
            )
            self.assertIn(2967, storage.load_locked(db, primary[2])["running"])
            self.assertEqual(storage.pending_rewards(db, primary[2]), [])
            rewards._item(db, self.store, owner, 2702, 3)

        self.assertIn("Delivered", perform(primary, pay)[1][0])
        self.assertEqual(perform(primary, pay)[0], [])
        reopened = self.reopen()
        next_generation = reopened.begin_session(primary[0])
        selected = reopened.select_character(primary[0], next_generation, primary[2])
        for character, material, tokens in (
            (selected, 2, 4),
            (reopened.character(neighbor[0], neighbor[2]), 12, 0),
        ):
            for reference, expected in ((2702, material), (20672, tokens)):
                self.assertEqual(
                    complete_owned_item_quantity(character, (reference,)),
                    expected,
                )
        self.assertGreater(selected["xp"], XP_BY_LEVEL[21])
        with reopened.connection() as db:
            self.assertIn(6206, storage.load_locked(db, primary[2])["objectives"])
            self.assertNotIn(6206, storage.load_locked(db, neighbor[2])["objectives"])
            paid = db.execute(
                "SELECT reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=2967 ORDER BY reward_key",
                (primary[2],),
            ).fetchall()
            self.assertEqual([row["reward_key"] for row in paid], ["4647", "4648"])
            self.assertTrue(all(row["delivered_at"] is not None for row in paid))
            self.assertEqual(lifecycle._native(db, identities), definitions)
