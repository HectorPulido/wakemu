"""Owner-only D218 native embarkation and paid vestibule, in an isolated schema."""

import json
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from wakfu_server import (
    combat_terrain,
    dungeon_difficulty,
    dungeon_entry_access,
    dungeon_exit,
    dungeon_fight_binding,
    dungeon_instances,
    dungeon_progression,
    dungeon_runtime,
    dungeon_runtime_config,
    dungeon_transport,
    native_catalog,
    native_scene_policy_authority,
    native_scene_start,
    neo_raid_route,
    neo_raid_dialogue,
    neo_regeneration,
)
from wakfu_server.achievements import (
    neo_feca_outing,
    neo_raid_claims,
    neo_raid_scope,
    service,
    source_quest_encounters,
    storage,
)
from wakfu_server.combat_group_store import PersistentGroups
from wakfu_server.combat import fight_store
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity
from wakfu_server.inventory_items import grant
from wakfu_server.progression import XP_BY_LEVEL
from test_neo_raid_208_postgres import fixture_app


FIXTURES = Path(".runtime/quest-archetypes/line38-neo-raids")


class NeoRaid218PostgresTests(PostgresCase):
    def test_scoped_native_portal_keeps_room_closed_until_exact_payment(self):
        config_path = FIXTURES / "d218-paid-config.json"
        seed_path = FIXTURES / "d218-paid-scene-normalized.sql"
        if not (config_path.exists() and seed_path.exists()):
            self.skipTest("Build the detached D218 paid scene candidate")
        config = json.loads(config_path.read_bytes())
        account = self.store.register("neo-raid-218", "isolated-password")["id"]
        owner = self.store.create_character(account, "Neo Feca Owner")["id"]
        other = self.store.create_character(account, "Neo Feca Foreign")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        with native_catalog._database().connection() as source:
            difficulty = source.execute(
                "SELECT value FROM settings WHERE name='dungeon_difficulty_catalog'"
            ).fetchone()["value"]
            native = source.execute(
                "SELECT revision,definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=(SELECT revision FROM native_quest_metadata_releases "
                "ORDER BY imported_at DESC LIMIT 1) AND definition_id IN (5606,5608,5609,5610)"
            ).fetchall()
        revision = native[0]["revision"]
        key = config["route"]["key"]
        with self.store.connection() as db:
            schema = db.execute("SELECT current_schema AS name").fetchone()["name"]
            # The stored seed targets the production schema by default. Keep
            # this fixture inside the dedicated migrated case schema.
            self.assertRegex(schema, r"^case_[0-9a-f]{32}$")
            db.execute(
                seed_path.read_text().replace(
                    "public.native_scene_", schema + ".native_scene_"
                )
            )
            dungeon_runtime_config.install_configuration(db, config)
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({}),
                    b"exact hunt in isolated paid scene",
                    len(native),
                ),
            )
            for row in native:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions VALUES (%s,%s,%s)",
                    (revision, row["definition_id"], Jsonb(row["data"])),
                )
            db.execute(
                "UPDATE achievement_scaled_xp_active SET enabled=TRUE WHERE singleton"
            )
            for name, value in (
                ("dungeon_difficulty_catalog", difficulty),
                (
                    neo_raid_scope.SETTING,
                    dict(
                        version=1,
                        revision=revision,
                        unlocked=10,
                        owners=[[account, owner]],
                        routes=[[218, key, config["version"]]],
                    ),
                ),
            ):
                db.execute(
                    "INSERT INTO settings(name,value) VALUES(%s,%s) "
                    "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                    (name, Jsonb(value)),
                )
            db.execute(
                "UPDATE characters SET map_id=1252,instance_id=0,x=-18,y=-148,z=-60,level=185 "
                "WHERE id=ANY(%s)",
                ([owner, other],),
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=ANY(%s)",
                (XP_BY_LEVEL[185], [owner, other]),
            )
            journal = storage.load_locked(db, owner)
            journal["completed"] = sorted(set(journal["completed"]) | {5609})
            journal["objectives"] = sorted(
                set(journal["objectives"]) | {11563, 11564, 11565}
            )
            storage.store(db, owner, journal)
            rules = native_scene_policy_authority.rules(db)
            self.assertEqual(len(rules), 1)
            self.assertEqual(rules[0]["source_id"], 35293)
            foreign = self.store.character(account, other, db)
            self.assertFalse(
                neo_raid_route.entry_allowed(
                    db, self.store, foreign, neo_raid_route.neo.BY_DUNGEON[218]
                )
            )
            db.execute(
                "UPDATE characters SET map_id=1464,x=3,y=6,z=0 WHERE id=%s", (owner,)
            )
            hq_character = self.store.character(account, owner, db)

        app = fixture_app(self.store, account, generation, hq_character)
        app.state.body = neo_raid_dialogue.TABLE_ACTION
        self.assertTrue(neo_raid_dialogue.visit_table(app))
        self.assertTrue(neo_raid_dialogue.command(app, "!neo hunt 5606"))

        registered = dungeon_instances._load_routes([config["route"]])
        geometry = combat_terrain.map_geometry(1457)
        groups = PersistentGroups(self.store)
        with self.store.connection() as db:
            binding = next(
                row
                for row in source_quest_encounters._all_bindings()
                if row["id"] == neo_feca_outing.BINDING
            )
            profile = source_quest_encounters._document_for(binding)
            source_quest_encounters.publish(db, profile, revision)
            db.execute(
                "UPDATE characters SET map_id=1252,x=-20,y=-148,z=-60 WHERE id=ANY(%s)",
                ([owner, other],),
            )
            player = self.store.character(account, owner, db)
            foreign = self.store.character(account, other, db)
            first = neo_feca_outing.start(db, self.store, groups, player)
            second = neo_feca_outing.start(db, self.store, groups, player)
            self.assertEqual(first["target"], second["target"])
            with self.assertRaisesRegex(ValueError, "Neo|Neopandora"):
                neo_feca_outing.start(db, self.store, groups, foreign)
            (owned_group,) = db.execute(
                "SELECT map_id,instance_id,group_id,members FROM combat_groups "
                "WHERE map_id=1252 AND instance_id=0",
            ).fetchall()
            private_group = dict(
                key=(1252, 0, owned_group["group_id"]),
                members=owned_group["members"],
            )
            self.assertEqual(
                [member["ref"] for member in private_group["members"]], [5841] * 4
            )
            self.assertEqual(
                source_quest_encounters.visible_groups(db, [private_group], owner),
                [private_group],
            )
            self.assertEqual(
                source_quest_encounters.visible_groups(db, [private_group], other),
                [],
            )
            self.assertTrue(
                source_quest_encounters.solo_source_group(
                    db,
                    player,
                    private_group["members"],
                    private_group["key"],
                )
            )
            self.assertFalse(
                any(i["reference"] == 29719 for i in player["inventory_items"])
            )
            db.execute("UPDATE characters SET x=-18,y=-148,z=-60 WHERE id=%s", (owner,))
        with (
            patch.object(
                dungeon_instances,
                "_ROUTES",
                {**dungeon_instances._ROUTES, **registered},
            ),
            patch.object(native_scene_start, "_runtime_rules", return_value=rules),
        ):
            resolved = dungeon_transport.resolve_route(
                1252, 31868, 4755, flag=1, mode=1
            )
            admitted = dungeon_transport.enter_resolved(
                self.store,
                account,
                generation,
                owner,
                resolved,
                criterion_allowed=lambda who, criterion: dungeon_entry_access.evaluate(
                    self.store,
                    criterion,
                    character=who,
                    destination_map_id=1457,
                ),
                source_allowed=lambda who, source: tuple(who[k] for k in "xyz")
                in {tuple(p[k] for k in "xyz") for p in source["approach_positions"]},
                initialize_instance=lambda db, row: dungeon_runtime.initialize_instance(
                    db,
                    row,
                    groups=groups,
                    geometry=geometry,
                    store=self.store,
                ),
                resolve_destination=dungeon_runtime.entry_destination,
            )
            instance = admitted["instance_id"]
            (transition,) = dungeon_instances.pending_transitions(
                self.store, account, generation, owner
            )
            self.assertTrue(
                dungeon_instances.acknowledge_transition(
                    self.store,
                    account,
                    generation,
                    owner,
                    transition["event_id"],
                )
            )
            with self.store.connection() as db:
                self.assertEqual(
                    dungeon_difficulty.selection(db, instance)["competitive_max_level"],
                    185,
                )
                _, current_config = dungeon_runtime.configuration_for_instance(
                    db, instance
                )
                self.assertFalse(
                    native_scene_start.can_spawn(current_config["topology"])
                )
                self.assertEqual(
                    [
                        struct.unpack_from(">q", p)[0]
                        for _, p in native_scene_start.packets(
                            current_config["topology"]
                        )
                    ],
                    [35293, 35294, 35295, 35296],
                )
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) AS n FROM combat_groups WHERE instance_id=%s",
                        (instance,),
                    ).fetchone()["n"],
                    0,
                )
                db.execute("UPDATE characters SET x=10,y=22,z=0 WHERE id=%s", (owner,))

            body = struct.pack(">qHH", 35293, 0, 0)

            def pay():
                return native_scene_start.start(
                    self.store,
                    account,
                    generation,
                    self.store.character(account, owner),
                    body,
                    groups=groups,
                    geometry=geometry,
                    blocked=False,
                    is_hero=False,
                )

            with self.assertRaisesRegex(ValueError, "item|Item"):
                pay()
            character = self.store.character(account, owner)
            grant(
                self.store,
                account,
                generation,
                owner,
                reference=29719,
                quantity=2,
                container=character["inventory_containers"][0]["uid"],
                slot=20,
                allowed_references={29719},
            )
            paid = pay()
            self.assertFalse(paid["replay"])
            self.assertEqual(sum(r["consumed"] for r in paid["payment"]), 1)
            self.assertEqual(
                sorted(m["ref"] for m in paid["group"]["members"]),
                [5041, 5042, 5043, 5805],
            )
            self.assertEqual(len(paid["packets"]), 4)
            retry = pay()
            self.assertTrue(retry["replay"])
            self.assertEqual(retry["payment"], [])
            with self.store.connection() as db:
                self.assertEqual(
                    db.execute(
                        "SELECT count(*) AS n FROM native_scene_start_receipts WHERE instance_id=%s",
                        (instance,),
                    ).fetchone()["n"],
                    1,
                )
                self.assertEqual(
                    db.execute(
                        "SELECT sum(quantity) AS n FROM inventory_items WHERE character_id=%s AND reference=29719",
                        (owner,),
                    ).fetchone()["n"],
                    1,
                )
                _, projected = dungeon_runtime.configuration_for_instance(db, instance)
                self.assertTrue(native_scene_start.can_spawn(projected["topology"]))

            with self.store.connection() as db:
                db.execute("UPDATE characters SET x=11,y=8,z=0 WHERE id=%s", (owner,))
                entrant = self.store.character(account, owner, db)
                spawn = db.execute(
                    "SELECT group_id FROM dungeon_room_spawn_receipts "
                    "WHERE instance_id=%s AND room_order=1",
                    (instance,),
                ).fetchone()
                original_group = (1457, instance, spawn["group_id"])
                self.assertEqual(paid["group"]["group_id"], original_group[2])

            fixture = SimpleNamespace()

            def bind(db, fight_id):
                dungeon_fight_binding.bind_room_group(
                    db, original_group, owner, fight_id
                )
                self.assertTrue(
                    neo_raid_route.freeze_scoped_mode(db, entrant, fight_id)
                )
                self.assertTrue(
                    neo_regeneration.freeze_fight_configuration(
                        db,
                        fixture,
                        scoped_neo=neo_raid_route.freeze_scoped_mode(
                            db, entrant, fight_id
                        ),
                    )
                )
                self.assertFalse(neo_regeneration.mode_from_database(db))

            fight_id = fight_store.create(
                self.store, account, generation, owner, on_created=bind
            )
            lease, roster = groups.claim(original_group, generation, fight_id)
            self.assertEqual(
                sorted(monster["ref"] for monster in roster), [5041, 5042, 5043, 5805]
            )
            fixture.id, fixture.phase, fixture.winner = fight_id, "finished", 0
            fixture.actors = {
                owner: SimpleNamespace(
                    id=owner, level=185, controlled=True, owner_id=account, team=0, hp=1
                ),
                **{
                    monster["id"]: SimpleNamespace(
                        id=monster["id"], controlled=False, team=1, hp=0
                    )
                    for monster in roster
                },
            }
            fixture.events = [
                {"kind": "death", "actor_id": monster["id"]} for monster in roster
            ]
            with self.store.connection() as db:
                self.assertTrue(groups.finish(lease, defeated=True, db=db))
                fight_store.finish(self.store, db, account, generation, owner, fight_id)
                self.assertTrue(
                    dungeon_progression.settle_encounter(db, fixture)["completed"]
                )
                service.settle(db, self.store, entrant, fixture, roster)
                journal = storage.load_locked(db, owner)
                self.assertIn(5606, journal["completed"])
                self.assertIn(11560, journal["objectives"])
                self.assertEqual(journal["variables"]["826"], 1)
                self.assertEqual(neo_raid_claims._lifetime(db, owner), {218})
                xp = db.execute(
                    "SELECT awarded_xp FROM achievement_flat_xp_rates "
                    "WHERE character_id=%s AND achievement_id=5606 AND reward_key='10474'",
                    (owner,),
                ).fetchone()["awarded_xp"]
                self.assertGreater(xp, 0)
                service.settle(db, self.store, entrant, fixture, roster)
                self.assertEqual(storage.load_locked(db, owner), journal)
                db.execute("UPDATE characters SET x=11,y=23,z=0 WHERE id=%s", (owner,))

        returned = dungeon_exit.leave(
            self.store,
            account,
            generation,
            owner,
            struct.pack(">qiBi", 35292, 4034, 0, 2),
            source_allowed=lambda who, source: tuple(who[k] for k in "xyz")
            == tuple(source[k] for k in "xyz"),
            in_fight=lambda _character: False,
        )
        self.assertEqual(
            tuple(returned[k] for k in ("map_id", "instance_id", "x", "y", "z")),
            (1252, 0, -18, -148, -60),
        )
        (exit_event,) = dungeon_instances.pending_transitions(
            self.store, account, generation, owner
        )
        self.assertEqual(exit_event["transition_kind"], "exit")
        self.assertTrue(
            dungeon_instances.acknowledge_transition(
                self.store, account, generation, owner, exit_event["event_id"]
            )
        )
        reopened = self.reopen()
        next_generation = reopened.begin_session(account)
        selected = reopened.select_character(account, next_generation, owner)
        self.assertEqual(
            tuple(selected[k] for k in ("map_id", "instance_id", "x", "y", "z")),
            (1252, 0, -18, -148, -60),
        )
        self.assertEqual(
            dungeon_instances.pending_transitions(
                reopened, account, next_generation, owner
            ),
            (),
        )
        self.assertEqual(complete_owned_item_quantity(selected, (20752,)), 1)
        self.assertEqual(complete_owned_item_quantity(selected, (32817,)), 10)
        with reopened.connection() as db:
            self.assertEqual(storage.load_locked(db, owner), journal)
            receipt = db.execute(
                "SELECT reward_key,payload,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "AND achievement_id=5606 ORDER BY reward_key",
                (owner,),
            ).fetchall()
            self.assertEqual(
                [
                    (
                        r["reward_key"],
                        r["payload"]["aeV"],
                        r["payload"]["ckl"],
                        r["delivered"],
                    )
                    for r in receipt
                ],
                [
                    ("10474", 17, [4000], True),
                    ("10475", 5, [20752, 1], True),
                    ("10476", 5, [32817, 10], True),
                ],
            )
            actual_xp = db.execute(
                "SELECT xp FROM character_progression WHERE character_id=%s", (owner,)
            ).fetchone()["xp"]
            self.assertEqual(actual_xp, XP_BY_LEVEL[185] + xp)
            self.assertEqual(
                db.execute(
                    "SELECT m.status,i.status AS instance_status "
                    "FROM dungeon_instance_members m JOIN dungeon_instances i USING(instance_id) "
                    "WHERE m.instance_id=%s AND m.character_id=%s",
                    (instance, owner),
                ).fetchone(),
                {"status": "returned", "instance_status": "closed"},
            )
            self.assertFalse(neo_regeneration.mode_from_database(db))
