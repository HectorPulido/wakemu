"""Isolated original D208 entry, scoped finals, native payout and return."""

import json
from contextlib import nullcontext
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from wakfu_server import (
    combat_terrain,
    dungeon_entry_access,
    dungeon_exit,
    dungeon_fight_binding,
    dungeon_instances,
    dungeon_progression,
    dungeon_runtime,
    dungeon_runtime_config,
    dungeon_transport,
    native_catalog,
    neo_raid_dialogue,
    neo_raid_route,
    neo_regeneration,
    npc_dialogue,
    owned_physical_offers,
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

FIXTURE = Path(".runtime/quest-archetypes/line38-neo-raids/d208-config.json")


def fixture_app(store, account, generation, character):
    return SimpleNamespace(
        state=SimpleNamespace(
            account_id=account,
            generation=generation,
            character=character,
            loaded=True,
            fight=None,
            spectator_session=None,
            bag_session=None,
            environment_ticket=None,
            npc_dialogue_session=None,
            connection=None,
            service=None,
            opcode=0,
            body=b"",
        ),
        runtime=SimpleNamespace(
            STORE=store,
            POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
            flush_positions=lambda **_: None,
            send=lambda *_: None,
        ),
        environment_blocked=lambda: False,
        publish_settled_quest_packets=lambda _packets: None,
    )


class NeoRaid208PostgresTests(PostgresCase):
    def test_owned_route_exact_native_daily_jonk_and_public_return(self):
        if not FIXTURE.exists():
            self.skipTest(
                "Run prepare_neo_raid_208.py with the installed D208 geometry"
            )
        configuration = json.loads(FIXTURE.read_bytes())
        account = self.store.register("neo-raid-208", "isolated-password")["id"]
        owner = self.store.create_character(account, "Neo Route Owner")["id"]
        foreign = self.store.create_character(account, "Neo Route Foreign")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)

        with native_catalog._database().connection() as source:
            revision = source.execute(
                "SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1"
            ).fetchone()["revision"]
            native = source.execute(
                "SELECT definition_id,data FROM native_quest_metadata_definitions "
                "WHERE revision=%s AND definition_id=ANY(%s)",
                (revision, [5596, 5608, 5609, 5610, 5611]),
            ).fetchall()
        with self.store.connection() as db:
            dungeon_runtime_config.install_configuration(db, configuration)
            db.execute(
                "UPDATE achievement_scaled_xp_active SET enabled=TRUE WHERE singleton"
            )
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({"fixture": "Neo D208 native rows"}),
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
                            unlocked=2,
                            owners=[[account, owner]],
                            routes=[[208, neo_raid_route.ROUTE, 1]],
                        )
                    ),
                ),
            )
            db.execute(
                "UPDATE characters SET map_id=527,instance_id=0,x=-1,y=-160,z=40 WHERE id=ANY(%s)",
                ([owner, foreign],),
            )
            journal = storage.load_locked(db, owner)
            # 5609 is covered by the intro suite. Start from its stated
            # earned checkpoint and use actual source-bound D208 afterwards.
            journal["completed"] = sorted(set(journal["completed"]) | {5609})
            journal["objectives"] = sorted(
                set(journal["objectives"]) | {11563, 11564, 11565}
            )
            storage.store(db, owner, journal)
            current = self.store.character(account, owner, db)
            self.assertFalse(neo_regeneration.mode_from_database(db))
            self.assertFalse(
                neo_raid_route.entry_allowed(
                    db, self.store, self.store.character(account, foreign, db)
                )
            )
            self.assertTrue(neo_raid_route.entry_allowed(db, self.store, current))
            db.execute(
                "UPDATE characters SET map_id=1464,x=3,y=6,z=0 WHERE id=%s", (owner,)
            )
            current = self.store.character(account, owner, db)

        app = fixture_app(self.store, account, generation, current)
        app.state.body = neo_raid_dialogue.TABLE_ACTION
        self.assertTrue(neo_raid_dialogue.visit_table(app))
        for quest in (5596, 5608):
            self.assertTrue(neo_raid_dialogue.command(app, f"!neo hunt {quest}"))
        with self.store.connection() as db:
            receipts = db.execute(
                "SELECT payload FROM character_achievement_events "
                "WHERE character_id=%s AND starts_with(event_key,'local-neo-hunt:')",
                (owner,),
            ).fetchall()
            self.assertEqual(
                {r["payload"]["source"]["object_id"] for r in receipts}, {35367}
            )
            db.execute(
                "UPDATE characters SET map_id=527,x=-1,y=-160,z=40 WHERE id=%s",
                (owner,),
            )
        entry = struct.pack(">qiBi", 24024, 4764, 1, 2)
        groups = PersistentGroups(self.store)
        geometry = combat_terrain.map_geometry(1460)
        route = dungeon_instances._load_routes([neo_raid_route.route_document()])
        # Install only into this detached test worker's registry.
        with patch.object(
            dungeon_instances,
            "_ROUTES",
            {
                **dungeon_instances._ROUTES,
                **route,
            },
        ):
            with self.store.connection() as db:
                current = self.store.character(account, owner, db)
                other = self.store.character(account, foreign, db)
                offers = owned_physical_offers.rows(db, self.store, current)
                (offer,) = [
                    row
                    for row in offers
                    if row["_physical_offer"]["route_key"] == neo_raid_route.ROUTE
                ]
                self.assertFalse(
                    any(
                        row["_physical_offer"]["route_key"] == neo_raid_route.ROUTE
                        for row in owned_physical_offers.rows(db, self.store, other)
                    )
                )
                _, resolved = owned_physical_offers.resolve(
                    db, self.store, current, offer["actor_id"], offer["action_ids"][0]
                )
                self.assertEqual(
                    resolved, dungeon_transport.resolve_request(527, entry)
                )
                self.assertTrue(resolved["difficulty_selection"]["competitive"])
            session = dungeon_transport.enter_resolved(
                self.store,
                account,
                generation,
                owner,
                resolved,
                criterion_allowed=lambda who, criterion: dungeon_entry_access.evaluate(
                    self.store,
                    criterion,
                    character=who,
                    destination_map_id=1460,
                ),
                source_allowed=lambda who, source: tuple(who[k] for k in "xyz")
                in {tuple(c[k] for k in "xyz") for c in source["approach_positions"]},
                initialize_instance=lambda db, row: dungeon_runtime.initialize_instance(
                    db,
                    row,
                    groups=groups,
                    geometry=geometry,
                    store=self.store,
                ),
                resolve_destination=dungeon_runtime.entry_destination,
            )
        instance = session["instance_id"]
        (arrival,) = dungeon_instances.pending_transitions(
            self.store, account, generation, owner
        )
        self.assertTrue(
            dungeon_instances.acknowledge_transition(
                self.store, account, generation, owner, arrival["event_id"]
            )
        )

        for order in (1, 2, 3):
            with self.store.connection() as db:
                current = self.store.character(account, owner, db)
                self.assertEqual(
                    (current["map_id"], current["instance_id"]), (1460, instance)
                )
                spawn = db.execute(
                    "SELECT group_id FROM dungeon_room_spawn_receipts "
                    "WHERE instance_id=%s AND room_order=%s",
                    (instance, order),
                ).fetchone()
                key = (1460, instance, spawn["group_id"])
            native_fight = SimpleNamespace()

            def bind(db, identity):
                dungeon_fight_binding.bind_room_group(db, key, owner, identity)
                self.assertTrue(
                    neo_raid_route.freeze_scoped_mode(db, current, identity)
                )
                self.assertTrue(
                    neo_regeneration.freeze_fight_configuration(
                        db,
                        native_fight,
                        scoped_neo=neo_raid_route.freeze_scoped_mode(
                            db, current, identity
                        ),
                    )
                )
                self.assertFalse(neo_regeneration.mode_from_database(db))
                self.assertFalse(
                    neo_raid_route.freeze_scoped_mode(
                        db,
                        dict(current, id=foreign),
                        identity,
                    )
                )

            fight_id = fight_store.create(
                self.store,
                account,
                generation,
                owner,
                on_created=bind,
            )
            lease, roster = groups.claim(key, generation, fight_id)
            native_fight.id = fight_id
            native_fight.phase, native_fight.winner = "finished", 0
            native_fight.actors = {
                owner: SimpleNamespace(
                    id=owner, level=35, controlled=True, owner_id=account, team=0, hp=1
                ),
                **{
                    monster["id"]: SimpleNamespace(
                        id=monster["id"], controlled=False, team=1, hp=0
                    )
                    for monster in roster
                },
            }
            native_fight.events = [
                {"kind": "death", "actor_id": monster["id"]} for monster in roster
            ]
            with self.store.connection() as db:
                self.assertTrue(groups.finish(lease, defeated=True, db=db))
                fight_store.finish(self.store, db, account, generation, owner, fight_id)
                terminal = dungeon_progression.settle_encounter(db, native_fight)
                self.assertIs(terminal["completed"], order == 3)
                service.settle(db, self.store, current, native_fight, roster)
                journal = storage.load_locked(db, owner)
                if order < 3:
                    self.assertNotIn(5596, journal["completed"])
                    dungeon_runtime.ensure_current_room(db, groups, instance, geometry)
                else:
                    self.assertIn(5596, journal["completed"])
                    self.assertIn(11550, journal["objectives"])
                    self.assertEqual(
                        (journal["variables"]["814"], journal["variables"]["826"]),
                        (1, 1),
                    )
                    service.settle(db, self.store, current, native_fight, roster)
                    self.assertEqual(storage.load_locked(db, owner), journal)

        with self.store.connection() as db:
            # Fixture walks on the original final room approach. Movement
            # beyond either gate is independently checked by the builder.
            db.execute("UPDATE characters SET x=19,y=11,z=-1 WHERE id=%s", (owner,))
        result = dungeon_exit.leave(
            self.store,
            account,
            generation,
            owner,
            struct.pack(">qiBi", 35287, 2020, 0, 2),
            source_allowed=lambda who, source: tuple(who[k] for k in "xyz")
            == tuple(source[k] for k in "xyz"),
            in_fight=lambda _character: False,
        )
        self.assertEqual((result["map_id"], result["instance_id"]), (527, 0))
        (return_event,) = dungeon_instances.pending_transitions(
            self.store, account, generation, owner
        )
        self.assertEqual(return_event["transition_kind"], "exit")
        self.assertTrue(
            dungeon_instances.acknowledge_transition(
                self.store, account, generation, owner, return_event["event_id"]
            )
        )
        self.assertEqual(
            dungeon_instances.pending_transitions(
                self.store, account, generation, owner
            ),
            (),
        )

        reopened = self.reopen()
        next_generation = reopened.begin_session(account)
        selected = reopened.select_character(account, next_generation, owner)
        self.assertEqual((selected["map_id"], selected["instance_id"]), (527, 0))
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
                "WHERE character_id=%s AND achievement_id=5596 ORDER BY reward_key",
                (owner,),
            ).fetchall()
            self.assertEqual(
                [row["reward_key"] for row in rewards], ["10444", "10445", "10446"]
            )
            self.assertTrue(all(row["delivered_at"] is not None for row in rewards))
            self.assertFalse(neo_regeneration.mode_from_database(db))
            self.assertEqual(neo_raid_claims._lifetime(db, owner), {208})
            db.execute(
                "UPDATE characters SET map_id=1464,instance_id=0,x=1,y=2,z=0 WHERE id=%s",
                (owner,),
            )
            jonk_character = reopened.character(account, owner, db)

        app = fixture_app(reopened, account, next_generation, jonk_character)
        app.state.opcode = npc_dialogue.OPEN_REQUEST
        app.state.body = struct.pack(">ibq", neo.JONK_ROOT, 2, neo_raid_claims.ACTOR)
        self.assertTrue(neo_raid_dialogue.handle(app))
        app.state.opcode = npc_dialogue.CHOICE_REQUEST
        app.state.body = struct.pack(">ii", neo.JONK_ROOT, 15315)
        self.assertTrue(neo_raid_dialogue.handle(app))
        prior = app.state.npc_dialogue_session
        app.state.body = struct.pack(">ii", 7187, 15318)
        self.assertTrue(neo_raid_dialogue.handle(app))
        app.state.npc_dialogue_session = prior
        with self.assertRaisesRegex(ValueError, "not available"):
            neo_raid_dialogue.handle(app)
        with reopened.connection() as db:
            state = storage.load_locked(db, owner)
            self.assertIn(5611, state["completed"])
            self.assertEqual(state["variables"]["827"], 1)
