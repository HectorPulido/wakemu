"""Isolated D217 native entry, stage gates, eligible daily payout and public return."""

import json
from pathlib import Path

from struct import pack
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from test_neo_raid_208_postgres import fixture_app

from extract_native_door_flow import shortest_path
from wakfu_server import (
    combat_terrain,
    dungeon_difficulty,
    dungeon_entry_access,
    dungeon_exit,
    dungeon_fight_binding,
    dungeon_instances,
    dungeon_physical_doors,
    dungeon_progression,
    dungeon_runtime,
    dungeon_runtime_config,
    dungeon_transport,
    native_catalog,
    neo_raid_dialogue,
    neo_raid_route,
    neo_regeneration,
)
from wakfu_server.achievements import (
    neo_raid_claims,
    neo_raid_contracts as neo,
    neo_raid_scope,
    service,
    storage,
)
from wakfu_server.combat import fight_store
from wakfu_server.combat.combat_group_store import PersistentGroups
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity

RAID = neo.BY_DUNGEON[217]
EXTERIOR = (-102, 46, 1)
EXIT = (35277, 4022)


def movement(path):
    return dict(
        start_position=dict(zip("xyz", path[0])),
        end_position=dict(zip("xyz", path[-1])),
        steps=[
            {"d" + axis: end[index] - start[index] for index, axis in enumerate("xyz")}
            for start, end in zip(path, path[1:])
        ],
    )


class NeoRaid217PostgresTests(PostgresCase):
    def test_exact_native_admission_stages_daily_rewards_and_public_return(self):
        config = json.loads(
            (
                Path(".runtime/quest-archetypes/line38-neo-raids/d217-config.json")
            ).read_bytes()
        )
        topology, route = config["topology"], config["route"]
        account = self.store.register("neo-raid-217", "isolated-password")["id"]
        owner = self.store.create_character(account, "Neo Sable Oak")["id"]
        foreign = self.store.create_character(account, "Neo Foreign Sable")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        with native_catalog._database().connection() as source:
            source.execute("SET TRANSACTION READ ONLY")
            revision = source.execute(
                "SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()["revision"]
            native = source.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id=ANY(%s)",
                (revision, [RAID.daily, neo.WEEKLY, neo.INTRODUCTION, neo.MILESTONE]),
            ).fetchall()
        self.assertEqual(len(native), 4)
        with self.store.connection() as db:
            cap = dungeon_difficulty.ceiling_band(
                dungeon_difficulty.definition(db, RAID.dungeon)["native_level"]
            )
            self.assertEqual(cap, 170)
            dungeon_runtime_config.install_configuration(db, config)
            db.execute(
                "UPDATE achievement_scaled_xp_active SET enabled=TRUE WHERE singleton"
            )
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": "Neo D217 native rows"}),
                    b"isolated native source",
                    len(native),
                ),
            )
            for row in native:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES (%s,%s,%s)",
                    (revision, row["definition_id"], Jsonb(row["data"])),
                )
            db.execute(
                "INSERT INTO settings(name,value) VALUES (%s,%s)",
                (
                    neo_raid_scope.SETTING,
                    Jsonb(
                        dict(
                            version=1,
                            revision=revision,
                            unlocked=RAID.minimum_unlock,
                            owners=[[account, owner]],
                            routes=[[RAID.dungeon, route["key"], config["version"]]],
                        )
                    ),
                ),
            )
            db.execute(
                "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s,level=%s WHERE id=ANY(%s)",
                (RAID.source_map, *EXTERIOR, cap, [owner, foreign]),
            )
            journal = storage.load_locked(db, owner)
            # Begin at the separately tested Neo introduction checkpoint.
            journal["completed"] = sorted(
                set(journal["completed"]) | {neo.INTRODUCTION}
            )
            journal["objectives"] = sorted(
                set(journal["objectives"]) | {11563, 11564, 11565}
            )
            storage.store(db, owner, journal)
            self.assertFalse(neo_regeneration.mode_from_database(db))
            self.assertFalse(
                neo_raid_route.entry_allowed(
                    db, self.store, self.store.character(account, foreign, db), RAID
                )
            )
            self.assertTrue(
                neo_raid_route.entry_allowed(
                    db, self.store, self.store.character(account, owner, db), RAID
                )
            )
            db.execute(
                "UPDATE characters SET map_id=1464,x=3,y=6,z=0 WHERE id=%s", (owner,)
            )
            hq = self.store.character(account, owner, db)

        app = fixture_app(self.store, account, generation, hq)
        app.state.body = neo_raid_dialogue.TABLE_ACTION
        self.assertTrue(neo_raid_dialogue.visit_table(app))
        for quest in (RAID.daily,):
            self.assertTrue(neo_raid_dialogue.command(app, f"!neo hunt {quest}"))
        with self.store.connection() as db:
            funded = db.execute(
                "SELECT payload FROM character_achievement_events "
                "WHERE character_id=%s AND starts_with(event_key,'local-neo-hunt:')",
                (owner,),
            ).fetchall()
            self.assertEqual(len(funded), 1)
            self.assertEqual(
                {row["payload"]["source"]["object_id"] for row in funded}, {35367}
            )
            # Isolated world fixture places the enrolled owner at the actual
            # exterior approach after native quest acceptance at HQ.
            db.execute(
                "UPDATE characters SET map_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
                (RAID.source_map, *EXTERIOR, owner),
            )

        entry = pack(">qiBi", RAID.entrance, RAID.destination, 1, 2)
        groups = PersistentGroups(self.store)
        geometry = combat_terrain.map_geometry(RAID.map_id)
        routes = dungeon_instances._load_routes([route])
        with patch.object(
            dungeon_instances, "_ROUTES", dict(dungeon_instances._ROUTES, **routes)
        ):
            visit = dungeon_transport.enter(
                self.store,
                account,
                generation,
                owner,
                RAID.source_map,
                entry,
                criterion_allowed=lambda who, criterion: dungeon_entry_access.evaluate(
                    self.store,
                    criterion,
                    character=who,
                    destination_map_id=RAID.map_id,
                ),
                source_allowed=lambda who, source: tuple(who[k] for k in "xyz")
                in {
                    tuple(cell[k] for k in "xyz")
                    for cell in source["approach_positions"]
                },
                initialize_instance=lambda db, row: dungeon_runtime.initialize_instance(
                    db, row, groups=groups, geometry=geometry, store=self.store
                ),
                resolve_destination=dungeon_runtime.entry_destination,
            )
        instance = visit["instance_id"]
        (arrival,) = dungeon_instances.pending_transitions(
            self.store, account, generation, owner
        )
        self.assertTrue(
            dungeon_instances.acknowledge_transition(
                self.store, account, generation, owner, arrival["event_id"]
            )
        )

        movement_geometry = topology["exploration_geometry"]
        candidate_cells = set(map(tuple, movement_geometry["cells"]))
        safe_edges = [
            (a, b)
            for a, b in movement_geometry["edges"]
            if abs(a[0] - b[0]) + abs(a[1] - b[1]) == 1 and -16 <= b[2] - a[2] <= 15
        ]

        def walk(target, *, unlocked, complete=False):
            current = self.store.character(account, owner)
            origin = tuple(current[k] for k in "xyz")
            blocked = dungeon_physical_doors.blocked_cells(
                topology, unlocked, completed=complete
            )
            path = shortest_path(safe_edges, origin, target, blocked)
            self.assertTrue(path)
            request = movement(path)
            if unlocked > 1 and not complete:
                with self.assertRaises(ValueError):
                    dungeon_physical_doors.validate_movement(
                        topology, request, unlocked_room=unlocked - 1
                    )
            permitted = dungeon_physical_doors.validate_movement(
                topology, request, unlocked_room=unlocked, completed=complete
            )
            self.assertEqual(permitted, tuple(target))
            return self.store.move(
                account,
                generation,
                owner,
                dict(zip("xyz", origin)),
                dict(zip("xyz", permitted)),
            )

        for order, room in enumerate(topology["rooms"], 1):
            current = walk(room["anchor"], unlocked=order)
            self.assertEqual(
                (current["map_id"], current["instance_id"]), (RAID.map_id, instance)
            )
            with self.store.connection() as db:
                spawned = db.execute(
                    "SELECT room_order,group_id FROM dungeon_room_spawn_receipts "
                    "WHERE instance_id=%s ORDER BY room_order",
                    (instance,),
                ).fetchall()
                self.assertEqual(
                    [row["room_order"] for row in spawned], list(range(1, order + 1))
                )
                key = (RAID.map_id, instance, spawned[-1]["group_id"])
            fight = SimpleNamespace()

            def bind(db, identity):
                dungeon_fight_binding.bind_room_group(db, key, owner, identity)
                scoped = neo_raid_route.freeze_scoped_mode(db, current, identity)
                self.assertTrue(scoped)
                self.assertTrue(
                    neo_regeneration.freeze_fight_configuration(
                        db, fight, scoped_neo=scoped
                    )
                )
                self.assertFalse(
                    neo_raid_route.freeze_scoped_mode(
                        db, dict(current, id=foreign), identity
                    )
                )

            fight_id = fight_store.create(
                self.store, account, generation, owner, on_created=bind
            )
            lease, roster = groups.claim(key, generation, fight_id)
            fight.id, fight.phase, fight.winner = fight_id, "finished", 0
            fight.actors = {
                owner: SimpleNamespace(
                    id=owner, level=cap, controlled=True, owner_id=account, team=0, hp=1
                ),
                **{
                    monster["id"]: SimpleNamespace(
                        id=monster["id"], controlled=False, team=1, hp=0
                    )
                    for monster in roster
                },
            }
            fight.events = [
                {"kind": "death", "actor_id": monster["id"]} for monster in roster
            ]
            with self.store.connection() as db:
                self.assertTrue(groups.finish(lease, defeated=True, db=db))
                fight_store.finish(self.store, db, account, generation, owner, fight_id)
                terminal = dungeon_progression.settle_encounter(db, fight)
                self.assertIs(terminal["completed"], order == 2)
                service.settle(db, self.store, current, fight, roster)
                progress = storage.load_locked(db, owner)
                if order < 2:
                    self.assertNotIn(RAID.daily, progress["completed"])
                    dungeon_runtime.ensure_current_room(db, groups, instance, geometry)
                else:
                    self.assertEqual(
                        sum(monster["ref"] == RAID.boss for monster in roster), 1
                    )
                    self.assertIn(RAID.daily, progress["completed"])
                    self.assertIn(RAID.objective, progress["objectives"])
                    self.assertEqual(progress["variables"]["826"], 1)
                    self.assertNotIn(str(RAID.counter), progress["variables"])
                    service.settle(db, self.store, current, fight, roster)
                    self.assertEqual(storage.load_locked(db, owner), progress)

        exit_binding = topology["physical_exit_objects"][-1]
        walk(exit_binding["native_approach_cells"][0], unlocked=2, complete=True)
        returned = dungeon_exit.leave(
            self.store,
            account,
            generation,
            owner,
            pack(">qiBi", *EXIT, 0, 2),
            source_allowed=lambda who, source: tuple(who[k] for k in "xyz")
            == tuple(source[k] for k in "xyz"),
            in_fight=lambda _actor: False,
        )
        self.assertEqual(
            tuple(returned[k] for k in ("map_id", "instance_id", *"xyz")),
            (RAID.source_map, 0, *EXTERIOR),
        )
        (receipt,) = dungeon_instances.pending_transitions(
            self.store, account, generation, owner
        )
        self.assertEqual(receipt["transition_kind"], "exit")
        self.assertTrue(
            dungeon_instances.acknowledge_transition(
                self.store, account, generation, owner, receipt["event_id"]
            )
        )
        self.assertEqual(
            dungeon_instances.pending_transitions(
                self.store, account, generation, owner
            ),
            (),
        )

        reopened = self.reopen()
        fresh = reopened.begin_session(account)
        selected = reopened.select_character(account, fresh, owner)
        self.assertEqual(
            tuple(selected[k] for k in ("map_id", "instance_id", *"xyz")),
            (RAID.source_map, 0, *EXTERIOR),
        )
        self.assertEqual(complete_owned_item_quantity(selected, (20752,)), 1)
        self.assertEqual(complete_owned_item_quantity(selected, (32817,)), 10)
        with reopened.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT m.status,i.status AS instance_status "
                    "FROM dungeon_instance_members m JOIN dungeon_instances i USING(instance_id) "
                    "WHERE m.instance_id=%s AND m.character_id=%s",
                    (instance, owner),
                ).fetchone(),
                {"status": "returned", "instance_status": "closed"},
            )
            rewards = db.execute(
                "SELECT reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=%s ORDER BY reward_key",
                (owner, RAID.daily),
            ).fetchall()
            self.assertEqual(
                [row["reward_key"] for row in rewards], ["10471", "10472", "10473"]
            )
            self.assertTrue(all(row["delivered_at"] is not None for row in rewards))
            self.assertEqual(neo_raid_claims._lifetime(db, owner), {RAID.dungeon})
            self.assertFalse(neo_regeneration.mode_from_database(db))
