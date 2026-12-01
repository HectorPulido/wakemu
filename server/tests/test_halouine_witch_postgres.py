"""Use real dungeon admission and settlement rows for Witch Hunt qualification."""

import struct
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from test_dungeon_progression import DungeonProgressionPostgresTests as DungeonFixture
from test_halouine_missions import DEFINITIONS, END, START
from wakfu_server import (
    dungeon_auto_exit,
    dungeon_entry_access,
    dungeon_instances,
    dungeon_runtime_config,
    dungeon_transport,
    generic_transports,
    native_catalog,
)
from wakfu_server.achievements import halouine_witch_quest as witch, storage
from wakfu_server.achievements.service import _event
from wakfu_server.dungeon_progression import (
    bind_encounter,
    initialize_run,
    settle_encounter,
)
from wakfu_server.dungeon_entry_payment import InsufficientEntranceItems


class HalouineWitchPostgresTests(PostgresCase):
    player = DungeonFixture.player
    party = DungeonFixture.party
    make_fight = DungeonFixture.make_fight

    def test_only_paid_fresh_visit_can_settle_its_own_final(self):
        current_time = [START]
        self.store.clock = lambda: current_time[0]
        members, party_id = self.party(2)
        payer, companion = members
        ids = [member["character"]["id"] for member in members]
        native = generic_transports.source(527, 20179)
        (destination,) = native["destinations"]
        route = dungeon_instances.EntryRoute(
            witch.ROUTE,
            witch.DUNGEON,
            witch.DUNGEON,
            527,
            20179,
            955,
            443,
            destination["criterion"],
            native_template_id=-1,
        )
        registry = patch.dict(dungeon_instances._ROUTES, {witch.ROUTE: route})
        registry.start()
        self.addCleanup(registry.stop)
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,1)",
                ("e" * 64, Jsonb({"fixture": "installed Witch Hunt"}), b"source"),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,632,%s)",
                ("e" * 64, Jsonb({"native": DEFINITIONS[632]})),
            )
            db.execute(
                "INSERT INTO dungeon_context_policy_versions(route_key,policy_version,template_id,definition_id,"
                "max_level,min_level,difficulty_level,is_difficulty_available,can_increase_difficulty,"
                "is_competitive_cancelled,allowed_ids,provenance) "
                "VALUES(%s,1,%s,%s,0,0,2,false,false,false,%s,%s)",
                (
                    route.key,
                    route.template_id,
                    route.definition_id,
                    [],
                    "Witch entry test policy",
                ),
            )
            db.execute(
                "INSERT INTO dungeon_context_active_policies(route_key,policy_version) VALUES(%s,1)",
                (route.key,),
            )
            db.execute(
                "UPDATE characters SET level=10,x=62,y=63,z=0 WHERE id=ANY(%s)", (ids,)
            )
            for owner_id in ids:
                journal = storage.load_locked(db, owner_id)
                journal["completed"].append(631)
                storage.store(db, owner_id, journal)

        def interact(member):
            owner_id = member["character"]["id"]
            current = self.store.character(member["account"], owner_id)
            return witch.interact(
                self.store,
                member["account"],
                member["generation"],
                current,
                witch.ACTIVATION,
                loaded=True,
                blocked=False,
            )

        self.assertFalse(interact(payer)["applied"])
        current_time[0] = START + 1
        with self.assertRaises(InsufficientEntranceItems):
            interact(payer)
        with self.store.connection() as db:
            self.assertNotIn(632, storage.load_locked(db, ids[0])["running"])
            bag = db.execute(
                "SELECT uid FROM inventory_containers WHERE character_id=%s AND kind=0 ORDER BY uid LIMIT 1",
                (ids[0],),
            ).fetchone()["uid"]
            db.execute(
                "INSERT INTO inventory_items(character_id,reference,quantity,container,slot) VALUES(%s,10375,8,%s,20)",
                (ids[0], bag),
            )
        self.assertTrue(interact(payer)["applied"])
        self.assertFalse(interact(payer)["applied"])
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT quantity FROM inventory_items WHERE character_id=%s AND reference=10375",
                    (ids[0],),
                ).fetchone()["quantity"],
                4,
            )
        current_time[0] += witch.AUTHORIZATION_MS // 1000
        self.assertTrue(interact(payer)["applied"])
        self.assertFalse(interact(payer)["applied"])
        with self.store.connection() as db:
            self.assertIsNone(
                db.execute(
                    "SELECT quantity FROM inventory_items WHERE character_id=%s AND reference=10375",
                    (ids[0],),
                ).fetchone()
            )
            db.execute("UPDATE characters SET x=57,y=63,z=0 WHERE id=ANY(%s)", (ids,))

        def enter(member=payer):
            return dungeon_transport.enter(
                self.store,
                member["account"],
                member["generation"],
                member["character"]["id"],
                527,
                struct.pack(">qiBi", 20179, 955, 0, 2),
                criterion_allowed=lambda character, criterion: dungeon_entry_access.evaluate(
                    self.store, criterion, character=character, destination_map_id=443
                ),
                source_allowed=lambda character, source: (
                    source["id"] == 20179
                    and tuple(character[axis] for axis in "xyz") == (57, 63, 0)
                ),
            )

        visit = enter()
        self.assertEqual(visit["party_id"], party_id)
        self.assertEqual(visit["start_map_id"], 443)
        self.assertFalse(visit["reused"])
        with self.store.connection() as db:
            self.assertIn(1448, storage.load_locked(db, ids[0])["objectives"])
            self.assertNotIn(1448, storage.load_locked(db, ids[1])["objectives"])
            outbox = db.execute(
                "SELECT character_id,mission_packets FROM dungeon_transition_outbox WHERE instance_id=%s "
                "ORDER BY character_id",
                (visit["instance_id"],),
            ).fetchall()
            self.assertEqual(
                outbox[0]["mission_packets"],
                [[13832, struct.pack(">qi", ids[0], 1448).hex()]],
            )
            self.assertEqual(outbox[1]["mission_packets"], [])

        rooms = tuple(
            SimpleNamespace(
                order=order,
                monsters=(
                    SimpleNamespace(
                        ref_id=breed,
                        count=1,
                        native_min_level=10,
                        native_max_level=20,
                        role="monster" if order == 1 else "boss",
                    ),
                ),
            )
            for order, breed in ((1, 2104), (2, 2096))
        )
        with self.store.connection() as db:
            initialize_run(
                db,
                visit["instance_id"],
                party_id,
                SimpleNamespace(
                    roster_ready=True, document_sha256="a" * 64, rooms=rooms
                ),
            )
        for order in (1, 2):
            fight_id = self.make_fight(payer)
            with self.store.connection() as db:
                db.execute(
                    "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) VALUES(%s,%s,%s,0)",
                    (fight_id, ids[1], companion["account"]),
                )
                bind_encounter(
                    db, visit["instance_id"], party_id, ids[0], fight_id, player_team=0
                )
                db.execute(
                    "UPDATE combat_fights SET status='finished' WHERE id=%s",
                    (fight_id,),
                )
                settlement = settle_encounter(
                    db, SimpleNamespace(id=fight_id, phase="finished", winner=0)
                )
                self.assertEqual(settlement["completed"], order == 2)

        fight = SimpleNamespace(
            id=fight_id,
            phase="finished",
            winner=0,
            actors={
                ids[0]: SimpleNamespace(
                    controlled=True, owner_id=payer["account"], team=0
                ),
                ids[1]: SimpleNamespace(
                    controlled=True, owner_id=companion["account"], team=0
                ),
                -2096: SimpleNamespace(controlled=False, team=1, hp=0),
            },
        )
        with self.store.connection() as db:
            owner = self.store.character(payer["account"], ids[0], db)
            other = self.store.character(companion["account"], ids[1], db)
            roster = [{"id": -2096, "ref": 2096}]
            event = _event(db, owner, fight, roster)
            self.assertEqual(event["completed_dungeon_id"], witch.DUNGEON)
            self.assertEqual(
                witch.settle(
                    db, self.store, owner, dict(event, original_breeds=[2104])
                ),
                [],
            )
            self.assertEqual(
                witch.settle(db, self.store, other, _event(db, other, fight, roster)),
                [],
            )
            packets = witch.settle(db, self.store, owner, event)
            self.assertIn((13832, struct.pack(">qi", ids[0], 1376)), packets)
            self.assertEqual(witch.settle(db, self.store, owner, event), [])
            self.assertIn(632, storage.load_locked(db, ids[0])["completed"])
            self.assertNotIn(632, storage.load_locked(db, ids[1])["completed"])
            self.assertEqual(
                db.execute(
                    "SELECT reward_key,cycle_key,delivered_at IS NOT NULL AS delivered "
                    "FROM character_achievement_reward_outbox WHERE character_id=%s AND achievement_id=632 "
                    "ORDER BY reward_key",
                    (ids[0],),
                ).fetchall(),
                [
                    {"reward_key": key, "cycle_key": "once", "delivered": True}
                    for key in ("3863", "791")
                ],
            )

        with native_catalog._database().connection() as published:
            published.execute("SET TRANSACTION READ ONLY")
            topology = dungeon_runtime_config.active_configuration(
                published, witch.ROUTE
            )["topology"]
        returned = dungeon_auto_exit.complete(
            self.store,
            visit["instance_id"],
            fight_id,
            topology=topology,
            in_fight=lambda _: False,
        )
        self.assertTrue(set(returned["members"]) == set(ids))
        self.assertEqual(returned["map_id"], 527)
        reopened = self.reopen()
        reopened.clock = self.store.clock
        generation = reopened.begin_session(payer["account"])
        selected = reopened.select_character(payer["account"], generation, ids[0])
        self.assertEqual((selected["map_id"], selected["instance_id"]), (527, 0))
        with reopened.connection() as db:
            self.assertIn(632, storage.load_locked(db, ids[0])["completed"])
            self.assertEqual(
                db.execute(
                    "SELECT count(*) AS n FROM character_achievement_reward_outbox "
                    "WHERE character_id=%s AND achievement_id=632 AND delivered_at IS NOT NULL",
                    (ids[0],),
                ).fetchone()["n"],
                2,
            )

        current_time[0] = END
        ordinary = self.player()
        ordinary_id = ordinary["character"]["id"]
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET level=10,x=57,y=63,z=0 WHERE id=%s",
                (ordinary_id,),
            )
        ordinary_visit = enter(ordinary)
        self.assertEqual(ordinary_visit["start_map_id"], 443)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT mission_packets FROM dungeon_transition_outbox WHERE instance_id=%s AND character_id=%s",
                    (ordinary_visit["instance_id"], ordinary_id),
                ).fetchone()["mission_packets"],
                [],
            )
            self.assertNotIn(632, storage.load_locked(db, ordinary_id)["running"])
