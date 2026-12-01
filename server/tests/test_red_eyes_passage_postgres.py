"""Exact source, owner settlement and durable ordinary departure for D150."""

import json
from pathlib import Path
from struct import pack
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
import test_dungeon_instances
from wakfu_server import (
    combat_terrain,
    dungeon_exit,
    dungeon_instances,
    dungeon_object_states,
    dungeon_runtime,
    dungeon_runtime_config,
    dungeon_transport,
    generic_transports,
    heroes,
    native_catalog,
)
from wakfu_server.achievements import (
    red_eyes,
    red_eyes_passage as annex,
    source_quest_encounters,
    storage,
)
from wakfu_server.combat.combat_group_store import PersistentGroups

CONFIG = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server"
    / "maps"
    / "owned_story_profiles"
    / "native-dungeon-150-red-eyes-v2.configuration.json"
)


class RedEyesPassageTests(PostgresCase):
    player = test_dungeon_instances.DungeonInstanceTests.player
    party = test_dungeon_instances.DungeonInstanceTests.party

    def test_only_current_clue_owner_gets_exact_native_annex_and_progress(self):
        self.store.clock = (
            lambda: (red_eyes.ANCHOR_MS + 3300 * red_eyes.WEEK_MS) / 1000 - 5
        )
        configuration = json.loads(CONFIG.read_bytes())
        topology = configuration["topology"]
        members, _ = self.party()
        owner, other = (member["character"]["id"] for member in members)
        leader, follower = members
        hero = self.store.create_character(leader["account"], "Annex Company Hero")[
            "id"
        ]
        heroes.add(self.store, leader["account"], leader["generation"], owner, hero)
        week = red_eyes.current_week(int(self.store.now().timestamp() * 1000))
        now_ms = int(self.store.now().timestamp() * 1000)
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            definition = db.execute(
                "SELECT revision,data FROM native_quest_metadata_definitions "
                "WHERE revision=(SELECT revision FROM native_quest_metadata_releases "
                "ORDER BY imported_at DESC LIMIT 1) AND definition_id=%s",
                (red_eyes.QUEST,),
            ).fetchone()
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES (%s,%s,%s,1)",
                (
                    definition["revision"],
                    Jsonb({}),
                    b"detached native Red Eyes definition",
                ),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions VALUES (%s,%s,%s)",
                (definition["revision"], red_eyes.QUEST, Jsonb(definition["data"])),
            )
            db.execute(
                "UPDATE characters SET level=170,map_id=1137,x=20,y=-173,z=0 "
                "WHERE id IN (%s,%s,%s)",
                (owner, other, hero),
            )
            dungeon_runtime_config.install_configuration(db, configuration)

        groups = PersistentGroups(self.store)
        routes = dungeon_instances._load_routes([configuration["route"]])
        with patch.dict(dungeon_instances._ROUTES, routes):
            visit = dungeon_transport.enter(
                self.store,
                leader["account"],
                leader["generation"],
                owner,
                1137,
                pack(">qiBi", 14584, 742, 0, 3),
                criterion_allowed=lambda *_: True,
                source_allowed=lambda *_: True,
                initialize_instance=lambda db, run: dungeon_runtime.initialize_instance(
                    db,
                    run,
                    groups=groups,
                    geometry=combat_terrain.map_geometry(296),
                    store=self.store,
                ),
                resolve_destination=dungeon_runtime.entry_destination,
            )
            instance = visit["instance_id"]

            with self.store.connection() as db:
                count = db.execute(
                    "SELECT count(*) AS n FROM dungeon_instance_members WHERE instance_id=%s",
                    (instance,),
                ).fetchone()["n"]
                self.assertEqual(count, 3)
                db.execute(
                    "UPDATE characters SET x=%s,y=%s,z=%s WHERE id IN (%s,%s)",
                    (*annex.APPROACH, owner, other),
                )
                # The companion clue/loot tests attest the Stasis award.
                # This isolated fixture supplies its committed result.
                db.execute(
                    "INSERT INTO character_recurring_mission_cycles "
                    "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES (%s,%s,%s,%s)",
                    (owner, red_eyes.QUEST, week, now_ms),
                )
                journal = storage.load_locked(db, owner)
                journal["running"] = [red_eyes.QUEST]
                journal["objectives"] = [red_eyes.CLUE]
                storage.store(db, owner, journal)
                storage.record_event(
                    db,
                    owner,
                    red_eyes._clue_key(week, instance),
                    dict(
                        kind="red_eyes_native_dungeon_clue",
                        owner=owner,
                        account_id=leader["account"],
                        week=week,
                        instance_id=instance,
                        fight_id=99,
                        stasis=3,
                    ),
                )

            with self.assertRaisesRegex(ValueError, "exit is locked"):
                self._leave(leader, annex.SOURCE, annex.DESTINATION_ID)
            with self.store.connection() as db:
                db.execute(
                    "UPDATE dungeon_room_runs SET status='completed',current_room=4 "
                    "WHERE instance_id=%s",
                    (instance,),
                )
                self.assertEqual(
                    annex.terminal_unlocks(db, self.store, instance, topology), ()
                )
            with self.assertRaisesRegex(ValueError, "annex is unavailable"):
                self._leave(leader, annex.SOURCE, annex.DESTINATION_ID)
            with self.store.connection() as db:
                db.execute(
                    "INSERT INTO settings(name,value) VALUES ('red_eyes_weekly_enabled','true'::jsonb)"
                )
                self.assertEqual(
                    [
                        actor
                        for actor, _ in annex.terminal_unlocks(
                            db,
                            self.store,
                            instance,
                            topology,
                        )
                    ],
                    [owner],
                )
                shared = dungeon_object_states.packets(
                    topology,
                    [s for s in generic_transports._CATALOG if s["map_id"] == 296],
                    map_id=296,
                    instance_id=instance,
                    unlocked_room=4,
                    completed=True,
                )
                source = generic_transports.source(296, annex.SOURCE)
                self.assertIn(
                    dungeon_object_states.state_packet(
                        source,
                        map_id=296,
                        instance_id=instance,
                        visible=False,
                        usable=False,
                    ),
                    shared,
                )

            with self.assertRaisesRegex(ValueError, "your current Red Eyes clue"):
                self._leave(follower, annex.SOURCE, annex.DESTINATION_ID)
            clock = self.store.clock
            self.store.clock = lambda: clock() + 10
            try:
                with self.assertRaisesRegex(ValueError, "your current Red Eyes clue"):
                    self._leave(leader, annex.SOURCE, annex.DESTINATION_ID)
            finally:
                self.store.clock = clock
            with patch.object(
                source_quest_encounters, "on_red_eyes_passage", create=True
            ) as spawn:
                result = self._leave(leader, annex.SOURCE, annex.DESTINATION_ID)
            self.assertEqual(result["map_id"], 1210)
            self.assertEqual(result["instance_id"], 0)
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args.args[-1]["id"], owner)
            with self.store.connection() as db:
                journal = storage.load_locked(db, owner)
                self.assertEqual(
                    journal["objectives"], [red_eyes.CLUE, red_eyes.PASSAGE]
                )
                saved = self.store.character(leader["account"], owner, db)
                self.assertEqual(saved["map_id"], 1210)
                receipt = annex.current_passage(db, self.store, saved)
                self.assertEqual(
                    (receipt["instance_id"], receipt["fight_id"]), (instance, 99)
                )
                fresh_run = instance + 1
                storage.record_event(
                    db,
                    owner,
                    red_eyes._clue_key(week, fresh_run),
                    dict(
                        kind="red_eyes_native_dungeon_clue",
                        owner=owner,
                        account_id=leader["account"],
                        week=week,
                        instance_id=fresh_run,
                        fight_id=100,
                        stasis=3,
                    ),
                )
                self.assertEqual(
                    annex.annex_exited(db, self.store, saved, fresh_run), []
                )
                self.assertEqual(annex.current_passage(db, self.store, saved), receipt)
                self.assertEqual(
                    self.store.character(follower["account"], other, db)["instance_id"],
                    instance,
                )
                hero_row = self.store.character(leader["account"], hero, db)
                self.assertEqual(
                    (hero_row["map_id"], hero_row["instance_id"]), (1210, 0)
                )
                self.assertNotIn(
                    red_eyes.PASSAGE, storage.load_locked(db, hero)["objectives"]
                )
                db.execute("UPDATE characters SET x=72,y=-13,z=4 WHERE id=%s", (other,))
            events = dungeon_instances.pending_transitions(
                self.store, leader["account"], leader["generation"], owner
            )
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]["transition_kind"], "exit")
            self.assertTrue(events[0]["mission_packets"])
            self.assertEqual(self._leave(follower, 13333, 3980)["map_id"], 1137)

    def _leave(self, member, source_id, destination_id):
        def approach(character, source):
            positions = source["approach_positions"]
            if source["approach_blocks_center"] is False:
                positions = [*positions, source]
            position = tuple(character[axis] for axis in ("x", "y", "z"))
            return any(
                position == tuple(cell[axis] for axis in ("x", "y", "z"))
                for cell in positions
            )

        return dungeon_exit.leave(
            self.store,
            member["account"],
            member["generation"],
            member["character"]["id"],
            pack(">qiBi", source_id, destination_id, 0, 2),
            source_allowed=approach,
            in_fight=lambda _: False,
        )
