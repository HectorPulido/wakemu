"""Isolated end-to-end 837/1691 acceptance through retained dungeon custody."""

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
import uuid

from postgres_case import PostgresCase, isolated_test_url
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
from wakfu_server import (
    combat_group_store,
    dungeon_instances,
    dungeon_transport,
)
from wakfu_server.achievements import native_dungeon_entry_objectives, storage
from wakfu_server.maps import (
    dungeon_auto_transition,
    dungeon_entry_access,
    dungeon_hydration,
    dungeon_progression,
    dungeon_runtime,
    dungeon_runtime_config,
    dungeon_transition_delivery,
    kwismas_chain,
    kwismas_opening,
)


@unittest.skipUnless(
    os.environ.get("WAKFU_DATABASE_URL") and os.environ.get("WAKFU_POSTGRES_TEST_URL"),
    "runtime catalog and isolated PostgreSQL are required",
)
class KwismasChainPostgresTests(PostgresCase):
    ROUTE_KEY = "legacy-map-474-27425-977"
    TEST_NOW = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc).timestamp()

    def setUp(self):
        from wakfu_server.postgres import Database, migrate
        from wakfu_server.storage.store import Store

        url = isolated_test_url()
        password_file = os.environ.get("WAKFU_DATABASE_PASSWORD_FILE")
        admin = Database(url, password_file=password_file)
        self.addCleanup(admin.close)
        schema = "case_kwismas_" + uuid.uuid4().hex
        with admin.connection() as db:
            db.execute(f"CREATE SCHEMA {schema}")

        def cleanup_schema():
            with admin.connection() as db:
                db.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")

        self.addCleanup(cleanup_schema)
        self.database_url = make_conninfo(url, options=f"-c search_path={schema}")
        self.store = Store(self.database_url, password_file=password_file)
        self.addCleanup(self.store.close)

        # DDL locks accumulate across the hundreds of project migrations. The
        # isolated PostgreSQL service uses max_locks_per_transaction=64, so
        # migrate bounded prefixes in separate committed transactions.
        migrations = Path(__file__).resolve().parents[1] / "migrations"
        files = sorted(migrations.glob("*.sql"))
        for end in range(12, len(files) + 12, 12):
            high = min(end, len(files))
            with tempfile.TemporaryDirectory(prefix="kwismas-migrations-") as folder:
                prefix = Path(folder)
                for path in files[:high]:
                    (prefix / path.name).symlink_to(path)
                with self.store.connection() as db:
                    migrate(db, prefix)
            if high == len(files):
                break

        self.store.clock = lambda: self.TEST_NOW
        self.runtime_db = Database(
            os.environ["WAKFU_DATABASE_URL"],
            password_file=password_file,
        )
        self.addCleanup(self.runtime_db.close)
        self.previous_routes = dungeon_instances._ROUTES
        self.addCleanup(setattr, dungeon_instances, "_ROUTES", self.previous_routes)
        self._install_reviewed_inputs()

    def _install_reviewed_inputs(self):
        with self.runtime_db.connection() as source:
            config_row = source.execute(
                "SELECT q.configuration FROM dungeon_runtime_active_configurations a "
                "JOIN dungeon_runtime_configurations q USING(route_key,policy_version) "
                "WHERE a.route_key=%s AND a.policy_version=4",
                (self.ROUTE_KEY,),
            ).fetchone()
            route_registry = source.execute(
                "SELECT value FROM settings WHERE name='dungeon_runtime_routes'"
            ).fetchone()
            release = source.execute(
                "SELECT revision,source_sha256,source_export,definition_count "
                "FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()
            definitions = source.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id=ANY(%s)",
                (release["revision"], [836, 837, 1691]),
            ).fetchall()
        if (
            config_row is None
            or route_registry is None
            or release is None
            or len(definitions) != 3
        ):
            self.fail("Runtime route or native Kwismas definitions are incomplete")
        config = config_row["configuration"]
        self.assertEqual(self.ROUTE_KEY, config["route"]["key"])
        self.assertEqual(4, config["version"])
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,%s)",
                (
                    release["revision"],
                    Jsonb(release["source_sha256"]),
                    release["source_export"],
                    release["definition_count"],
                ),
            )
            for row in definitions:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions "
                    "(revision,definition_id,data) VALUES(%s,%s,%s)",
                    (release["revision"], row["definition_id"], Jsonb(row["data"])),
                )
            db.execute(
                "INSERT INTO settings(name,value) VALUES('dungeon_runtime_routes',%s)",
                (Jsonb(route_registry["value"]),),
            )
            dungeon_runtime_config.install_configuration(db, config)
        dungeon_instances.load_runtime_routes(self.store)
        self.configuration = config

    def _player_at_workshop(self):
        account = self.store.register(
            "kw" + uuid.uuid4().hex[:12], "kwismas-test-password"
        )["id"]
        suffix = "".join(
            chr(ord("A") + int(digit, 16)) for digit in uuid.uuid4().hex[:8]
        )
        character = self.store.create_character(account, "Kwismas" + suffix)
        generation = self.store.begin_session(account, ttl=30_000)
        character = self.store.select_character(account, generation, character["id"])
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET level=25,map_id=472,instance_id=0,"
                "x=6,y=-90,z=-80 WHERE id=%s",
                (character["id"],),
            )
        character.update(map_id=472, instance_id=0, x=6, y=-90, z=-80, level=25)
        return {"account": account, "generation": generation, "character": character}

    def _seed_completed_836_and_activate_837(self, member):
        character = self.store.character(member["account"], member["character"]["id"])
        now_ms = int(self.store.now().timestamp() * 1000)
        with self.store.connection() as db, db.transaction():
            definitions = kwismas_opening._definitions(db, 836)
            definition = definitions[836]
            for objective in (1678, 1679, 1680, 1710):
                kwismas_opening._advance(
                    db,
                    self.store,
                    character,
                    definition,
                    now_ms,
                    source={
                        "source_kind": "isolated_836_prerequisite",
                        "objective": objective,
                    },
                    objective=objective,
                )
            state = storage.load_locked(db, character["id"])
            self.assertIn(836, state["completed"])
            kwismas_opening._advance(
                db,
                self.store,
                character,
                kwismas_opening._definitions(db, 837)[837],
                now_ms,
                source={"source_kind": "isolated_native_836_delivery"},
            )
            state = storage.load_locked(db, character["id"])
            self.assertIn(837, state["running"])

    def _deliver(self, member, *, entry=False):
        identity = member["character"]["id"]
        events = dungeon_instances.pending_transitions(
            self.store, member["account"], member["generation"], identity
        )
        self.assertEqual(1, len(events))
        event = events[0]
        location = {
            key: event["source_" + key]
            for key in ("map_id", "instance_id", "x", "y", "z")
        }

        def bootstrap(receipt):
            plan = dungeon_hydration.prepare_transition(
                self.store,
                member["account"],
                member["generation"],
                identity,
                receipt,
            )
            if entry:
                native_dungeon_entry_objectives.from_worker(
                    self.store,
                    member["account"],
                    member["generation"],
                    plan.character,
                )
            return True

        result = dungeon_transition_delivery.deliver_pending_transitions(
            self.store,
            member["account"],
            member["generation"],
            identity,
            worker_generation=member["generation"],
            current_location=lambda: location,
            in_fight=lambda: False,
            bootstrap=bootstrap,
        )
        self.assertEqual("delivered", result["state"])

    def _finish_room_and_advance(self, member, instance_id, groups, geometry, order):
        identity = member["character"]["id"]
        with self.store.connection() as db:
            spawned = dungeon_runtime.ensure_current_room(
                db, groups, instance_id, geometry
            )
            self.assertEqual(order, spawned["room_order"])
            fight_id = db.execute(
                "INSERT INTO combat_fights(status) VALUES('active') RETURNING id"
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) "
                "VALUES(%s,%s,%s,0)",
                (fight_id, identity, member["account"]),
            )
            dungeon_progression.bind_encounter(
                db,
                instance_id,
                db.execute(
                    "SELECT party_id FROM dungeon_instances WHERE instance_id=%s",
                    (instance_id,),
                ).fetchone()["party_id"],
                identity,
                fight_id,
                player_team=0,
            )
            db.execute(
                "UPDATE combat_fights SET status='finished' WHERE id=%s", (fight_id,)
            )
            result = dungeon_progression.settle_encounter(
                db,
                SimpleNamespace(id=fight_id, phase="finished", winner=0, actors={}),
            )
            self.assertTrue(result["victory"])
            self.assertEqual(order + 1, result["current_room"])
        moved = dungeon_auto_transition.advance(
            self.store,
            instance_id,
            fight_id,
            topology=self.configuration["topology"],
            in_fight=lambda _character_id: False,
        )
        next_anchor = next(
            room["anchor"]
            for room in self.configuration["topology"]["rooms"]
            if room["order"] == order + 1
        )
        self.assertEqual(tuple(next_anchor), tuple(moved[k] for k in ("x", "y", "z")))
        self._deliver(member)

    def test_current_season_retained_workshop_then_room3_storeroom_rewards_once(self):
        from wakfu_server import dungeon_transport as transport
        from wakfu_server.combat.combat_terrain import map_geometry
        from wakfu_server.objectives import seasonal_entry

        member = self._player_at_workshop()
        self._seed_completed_836_and_activate_837(member)
        now = self.store.now()
        self.assertGreater(now.timestamp(), kwismas_opening.ANCHOR / 1000)
        self.assertLess(now.timestamp() * 1000, kwismas_opening.CLOSE_MS)

        body = struct.pack(">qiBi", 27425, 977, 0, 2)
        resolved = transport.resolve_request(472, body)
        self.assertEqual(self.ROUTE_KEY, resolved["route"].key)
        geometry = map_geometry(474)
        groups = combat_group_store.PersistentGroups(self.store)
        entry = transport.enter(
            self.store,
            member["account"],
            member["generation"],
            member["character"]["id"],
            472,
            body,
            criterion_allowed=lambda actor, criterion: dungeon_entry_access.evaluate(
                self.store, criterion, character=actor, destination_map_id=474
            ),
            source_allowed=lambda actor, source: seasonal_entry.at_entrance(
                actor, source
            ),
            resolve_destination=dungeon_runtime.entry_destination,
            initialize_instance=lambda db, session: dungeon_runtime.initialize_instance(
                db, session, groups=groups, geometry=geometry, store=self.store
            ),
        )
        instance_id = entry["instance_id"]
        self.assertEqual(
            (-19, -2, 0), tuple(entry["destination"][k] for k in ("x", "y", "z"))
        )
        self._deliver(member, entry=True)
        state = self._state(member)
        self.assertIn(837, state["completed"])
        self.assertIn(1691, state["running"])
        self._assert_reward_claims(member, {1183})

        self._finish_room_and_advance(member, instance_id, groups, geometry, 1)
        self._finish_room_and_advance(member, instance_id, groups, geometry, 2)
        at_room3 = self.store.character(member["account"], member["character"]["id"])
        self.assertEqual(instance_id, at_room3["instance_id"])
        with self.store.connection() as db:
            progress = db.execute(
                "SELECT current_room,status FROM dungeon_room_runs WHERE instance_id=%s",
                (instance_id,),
            ).fetchone()
        self.assertEqual((3, "active"), (progress["current_room"], progress["status"]))
        target = (-34, -110, 8)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET x=%s,y=%s,z=%s WHERE id=%s",
                (*target, member["character"]["id"]),
            )
        at_room3.update(dict(zip(("x", "y", "z"), target)))

        @contextmanager
        def account_barrier(_account_id):
            yield

        session = SimpleNamespace(
            state=SimpleNamespace(
                character=at_room3,
                account_id=member["account"],
                generation=member["generation"],
            ),
            runtime=SimpleNamespace(
                STORE=self.store,
                POSITIONS=SimpleNamespace(account_barrier=account_barrier),
                flush_positions=lambda **_kwargs: None,
            ),
        )
        packets = kwismas_chain.visit_storeroom(
            session, [{"x": -33, "y": -110, "z": 8}, {"x": -34, "y": -110, "z": 8}]
        )
        self.assertTrue(packets)
        state = self._state(member)
        self.assertIn(1691, state["completed"])
        self.assertIn(3183, state["objectives"])
        self._assert_reward_claims(member, {1183, 3014, 3015, 2976})

        old_generation = member["generation"]
        self.store.clear_character(member["account"], old_generation)
        new_generation = self.store.begin_session(
            member["account"], ttl=30_000, previous_generation=old_generation
        )
        reselected = self.store.select_character(
            member["account"], new_generation, member["character"]["id"]
        )
        member["generation"] = new_generation
        self.assertEqual(instance_id, reselected["instance_id"])
        state = self._state(member)
        self.assertIn(837, state["completed"])
        self.assertIn(1691, state["completed"])
        self.assertIn(3183, state["objectives"])
        self._assert_reward_claims(member, {1183, 3014, 3015, 2976})

    def _state(self, member):
        with self.store.connection() as db, db.transaction():
            return storage.load_locked(db, member["character"]["id"])

    def _assert_reward_claims(self, member, expected):
        with self.store.connection() as db:
            rows = db.execute(
                "SELECT achievement_id,reward_key,count(*) AS count,"
                "bool_and(delivered_at IS NOT NULL) AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=ANY(%s) GROUP BY achievement_id,reward_key",
                (member["character"]["id"], [837, 1691]),
            ).fetchall()
        claims = {int(row["reward_key"]) for row in rows}
        self.assertEqual(expected, claims)
        self.assertTrue(all(row["count"] == 1 and row["delivered"] for row in rows))


if __name__ == "__main__":
    unittest.main()
