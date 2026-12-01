"""Exact seasonal owner actions, native period receipts and public return scope."""

from datetime import datetime, timezone
import struct
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import MagicMock, patch

from psycopg.types.json import Jsonb

from postgres_case import PostgresCase
from wakfu_server import (
    combat_drops,
    kwismas_clothing,
    kwismas_opening,
    native_catalog,
    native_quest_complex_loot,
    npc_approach_target,
    npc_world,
    quest_inventory,
)
from wakfu_server.achievements import lifecycle, source_quest_encounters, storage
from wakfu_server.actor_approach import approach_path
from wakfu_server.combat_geometry import published_geometry
from wakfu_server.ecology_feedback import information
from wakfu_server.progression import XP_BY_LEVEL


class KwismasFeedbackTests(TestCase):
    def test_recognized_closed_tree_sends_the_rejection_to_the_player(self):
        state = SimpleNamespace(
            character={"id": 41, "map_id": 337, "instance_id": 0},
            body=struct.pack(">qHH", kwismas_opening.TREE, 0, 0),
            account_id=21,
            generation="selected",
            loaded=True,
            environment_ticket=None,
            connection=object(),
            service="world",
        )
        app = MagicMock(state=state)
        app.environment_blocked.return_value = False
        reason = "Kwismas source is not available for this owner"
        with patch.object(kwismas_opening, "interact", side_effect=ValueError(reason)):
            self.assertTrue(kwismas_opening.handle(app))
        app.runtime.send.assert_called_once_with(
            state.connection, state.service, *information(reason)
        )
        app.publish_settled_quest_packets.assert_not_called()
        app.publish_public_transport.assert_not_called()


class KwismasOpeningTests(PostgresCase):
    def test_real_tree_and_attraction_use_owned_calendar_and_settle_once(self):
        account = self.store.register("seasonal-tree-owner", "test-password")["id"]
        owner = self.store.create_character(account, "Seasonal Tree")
        visitor_account = self.store.register("seasonal-visitor", "test-password")["id"]
        visitor = self.store.create_character(visitor_account, "Seasonal Visitor")
        generation = self.store.begin_session(account, ttl=2592000)
        self.store.select_character(account, generation, owner["id"])
        with native_catalog._database().connection() as published:
            rows = published.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=(SELECT revision FROM native_quest_metadata_releases "
                "ORDER BY imported_at DESC LIMIT 1) AND definition_id IN (834,835,836,837)"
            ).fetchall()
        revision = "a" * 64
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,4)",
                (revision, Jsonb({}), b"exact test subset"),
            )
            for row in rows:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions VALUES (%s,%s,%s)",
                    (revision, row["definition_id"], Jsonb(row["data"])),
                )
            db.execute(
                "UPDATE sessions SET expires_at=%s WHERE account_id=%s",
                (datetime(2027, 1, 3, tzinfo=timezone.utc), account),
            )

        def place(point, level=25, map_id=337):
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s,level=%s WHERE id=%s",
                    (map_id, *point, level, owner["id"]),
                )
                db.execute(
                    "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                    (XP_BY_LEVEL[level], owner["id"]),
                )

        def interact(source):
            return kwismas_opening.interact(
                self.store,
                account,
                generation,
                self.store.character(account, owner["id"]),
                struct.pack(">qHH", source, 0, 0),
                loaded=True,
                blocked=False,
            )

        def talk():
            return kwismas_opening.talk_to_father(
                self.store,
                account,
                generation,
                self.store.character(account, owner["id"]),
                loaded=True,
                blocked=False,
                character_provider=lambda: self.store.character(account, owner["id"]),
            )

        def scene(character):
            with self.store.connection() as db:
                return npc_world.load_scene(
                    db, 472, 0, character=character, store=self.store
                )

        clock_ms = kwismas_opening.ANCHOR
        with (
            patch.object(self.store, "clock", side_effect=lambda: clock_ms / 1000),
            patch.object(
                lifecycle.time, "time_ns", side_effect=lambda: clock_ms * 10**6
            ),
        ):
            place((51, -118, 0))
            with self.assertRaisesRegex(ValueError, "not available"):
                interact(kwismas_opening.TREE)
            clock_ms += 20_000
            place((51, -118, 0), level=24)
            with self.assertRaisesRegex(ValueError, "not available"):
                interact(kwismas_opening.TREE)
            place((50, -119, 0))
            with self.assertRaisesRegex(ValueError, "Approach"):
                interact(kwismas_opening.TREE)
            place((46, -121, 0))
            with self.assertRaisesRegex(ValueError, "not available"):
                interact(kwismas_opening.ATTRACTION)

            place((51, -118, 0))
            saved, packets = interact(kwismas_opening.TREE)
            self.assertIsNone(saved)
            self.assertIn(13422, [op for op, _ in packets])
            self.assertEqual(interact(kwismas_opening.TREE), (None, []))
            place((6, -5, -80), map_id=472)
            self.assertEqual(scene(self.store.character(account, owner["id"])), ())
            self.assertEqual(talk(), (None, []))
            place((46, -121, 0))
            saved, packets = interact(kwismas_opening.ATTRACTION)
            location = ("map_id", "instance_id", "x", "y", "z")
            self.assertEqual(
                tuple(saved[field] for field in location),
                tuple(kwismas_opening.DESTINATION[field] for field in location),
            )
            self.assertIn(13832, [op for op, _ in packets])
            place((46, -121, 0))
            saved, packets = interact(kwismas_opening.ATTRACTION)
            self.assertNotIn(13832, [op for op, _ in packets])

            with self.store.connection() as db:
                state = storage.load_locked(db, owner["id"])
                self.assertIn(834, state["completed"])
                self.assertIn(835, state["running"])
                self.assertTrue({1675, 1676} <= set(state["objectives"]))
                self.assertNotIn(1677, state["objectives"])
                self.assertEqual(
                    db.execute(
                        "SELECT achievement_id,reward_key,delivered_at IS NOT NULL AS delivered "
                        "FROM character_achievement_reward_outbox WHERE character_id=%s "
                        "AND achievement_id IN (834,835)",
                        (owner["id"],),
                    ).fetchall(),
                    [{"achievement_id": 834, "reward_key": "1180", "delivered": True}],
                )
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) AS n FROM character_achievement_events "
                        "WHERE character_id=%s AND event_key LIKE 'kwismas:%%'",
                        (owner["id"],),
                    ).fetchone()["n"],
                    4,
                )
            (father,) = scene(saved)
            with patch.object(npc_world, "interactions_enabled", return_value=False):
                spawn = npc_world.spawn(father)
                self.assertEqual(spawn[0], 12608)
                self.assertEqual(
                    spawn, npc_world.spawn(father, enabled_actions=father["action_ids"])
                )
            click = struct.pack(
                ">qq", kwismas_opening.FATHER_ACTOR, kwismas_opening.FATHER_ACTION
            )
            self.assertTrue(kwismas_opening.father_request(13222, click))
            self.assertEqual(
                npc_approach_target.resolve(self.store, saved, 13222, click), father
            )
            geometry = published_geometry(472)
            walkable_approaches = npc_approach_target.approach_cells(geometry, father)
            self.assertTrue(
                approach_path(geometry, (4, -3, -80), walkable_approaches.__contains__)
            )
            self.assertEqual(
                scene(dict(visitor, map_id=472, instance_id=0, level=25)), ()
            )
            with self.assertRaisesRegex(ValueError, "Walk up"):
                talk()
            place((6, -5, -80), map_id=472)
            original_ms = clock_ms
            clock_ms += kwismas_opening.PERIOD * 1000
            self.assertEqual(scene(self.store.character(account, owner["id"])), ())
            self.assertEqual(talk(), (None, []))
            clock_ms = original_ms
            session, packets = talk()
            self.assertIsNone(session)
            self.assertEqual(packets[0][0], 349)
            self.assertEqual(talk()[1][0][0], 349)
            self.assertEqual(
                scene(self.store.character(account, owner["id"])), (father,)
            )
            with self.store.connection() as db:
                state = storage.load_locked(db, owner["id"])
                self.assertIn(835, state["completed"])
                self.assertIn(1677, state["objectives"])
                self.assertIn(836, state["running"])
                self.assertFalse({1678, 1679, 1680, 1710} & set(state["objectives"]))
                event = db.execute(
                    "SELECT payload FROM character_achievement_events WHERE character_id=%s "
                    "AND event_key='kwismas:835:0:1677'",
                    (owner["id"],),
                ).fetchone()["payload"]
                self.assertEqual(event["kind"], "kwismas_local_conversation_objective")
                self.assertEqual(event["npc_reference"], 4885)
                self.assertEqual(event["action_id"], 1065)
                self.assertEqual(
                    db.execute(
                        "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                        "FROM character_achievement_reward_outbox WHERE character_id=%s "
                        "AND achievement_id=835 ORDER BY reward_key",
                        (owner["id"],),
                    ).fetchall(),
                    [
                        {"reward_key": "1181", "delivered": True},
                        {"reward_key": "1218", "delivered": True},
                    ],
                )
                for item, _ in kwismas_clothing.PAYMENTS.values():
                    quest_inventory.grant(db, owner["id"], item, 1)
            # Possession alone must not authorize a garment delivery.
            self.assertIsNone(talk()[0])
            garments = {item for item, _ in kwismas_clothing.PAYMENTS.values()}
            with patch.object(
                kwismas_clothing, "_owned_deliveries", return_value=garments
            ):
                for choice, (item, goal) in kwismas_clothing.PAYMENTS.items():
                    session, packets = talk()
                    self.assertEqual(packets[0][0], 12969)
                    request = struct.pack(">ii", kwismas_clothing.ROOT, choice)
                    paid_packets = kwismas_clothing.deliver(
                        self.store,
                        account,
                        generation,
                        self.store.character(account, owner["id"]),
                        session,
                        request,
                        blocked=False,
                    )
                    self.assertEqual(paid_packets[0][0], 12218)
                    self.assertEqual(
                        quest_inventory.quantity(
                            self.store.character(account, owner["id"]), (item,)
                        ),
                        0,
                    )
                    with self.store.connection() as db:
                        state = storage.load_locked(db, owner["id"])
                        self.assertIn(goal, state["objectives"])
                    with self.assertRaisesRegex(ValueError, "unavailable"):
                        kwismas_clothing.deliver(
                            self.store,
                            account,
                            generation,
                            self.store.character(account, owner["id"]),
                            session,
                            request,
                            blocked=False,
                        )
                self.assertEqual(paid_packets[-1][0], 12304)
            self.assertEqual(scene(self.store.character(account, owner["id"])), ())
            self.store.clear_character(account, generation)
            next_generation = self.store.begin_session(
                account, ttl=2592000, previous_generation=generation
            )
            self.store.select_character(account, next_generation, owner["id"])
            with self.store.connection() as db:
                state = storage.load_locked(db, owner["id"])
                self.assertIn(836, state["completed"])
                self.assertIn(837, state["running"])
                self.assertNotIn(1681, state["objectives"])
                self.assertEqual(
                    db.execute(
                        "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                        "FROM character_achievement_reward_outbox WHERE character_id=%s "
                        "AND achievement_id=836 ORDER BY reward_key",
                        (owner["id"],),
                    ).fetchall(),
                    [
                        {"reward_key": "1182", "delivered": True},
                        {"reward_key": "1198", "delivered": True},
                    ],
                )

    def test_kwismas_native_rows_preserve_chance_quantity_and_gate(self):
        binding = next(
            r
            for r in source_quest_encounters._all_bindings()
            if r["id"] == kwismas_clothing.BINDING
        )
        profile = source_quest_encounters._document_for(binding)
        revision = profile["native_metadata_revision"]
        with native_catalog._database().connection() as published:
            native = published.execute(
                "SELECT data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id=836",
                (revision,),
            ).fetchone()["data"]
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,1)",
                (revision, Jsonb({}), b"native clothes source test"),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions VALUES (%s,836,%s)",
                (revision, Jsonb(native)),
            )
            source_quest_encounters.publish(db, profile, revision)
            self.assertIsNotNone(source_quest_encounters._publication(db, binding))
        rows = [
            row
            for row in native_quest_complex_loot.contracts()
            if row["consumer"].get("kind") == kwismas_clothing.CONSUMER
        ]
        self.assertEqual(len(rows), 12)
        by_monster = combat_drops.native_drop_catalog()["monsters"]
        for row in rows:
            original = by_monster[row["monster_reference"]]
            native_quest_complex_loot.validate_native(row, original)
            (loot,) = [
                r for r in original if r["reference_id"] == row["item_reference"]
            ]
            self.assertEqual(
                (loot["probability"], loot["quantity_min"], loot["quantity_max"]),
                (0.05, 1, 1),
            )
