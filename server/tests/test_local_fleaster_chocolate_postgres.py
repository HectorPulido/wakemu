"""Exercise real Etnop and consumable transactions with isolated dated fights."""

from collections import Counter
from contextlib import nullcontext
from datetime import datetime, timezone
import struct
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from wakfu_server import (
    dungeon_difficulty,
    health_policy,
    native_catalog,
    npc_dialogue,
    npc_world,
)
from wakfu_server.achievements import lifecycle, local_etnop_daily, service, storage
from wakfu_server.achievements.local_fleaster_chocolate import CHOCOLATES
from wakfu_server.character_levels import XP_BY_LEVEL
from wakfu_server.cosmetic_store import load as cosmetics
from wakfu_server.inventory_consumable_effects import use


NPC = local_etnop_daily.PLACEMENT


class FleasterChocolatePostgresTests(PostgresCase):
    def install_sources(self):
        with native_catalog._database().connection() as db:
            db.execute("SET TRANSACTION READ ONLY")
            definitions = lifecycle._native(db, (2574, 2607, 2610))
        with self.store.connection() as db:
            revision = "e" * 64
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (
                    revision,
                    Jsonb({}),
                    b"isolated test with published native definitions",
                    3,
                ),
            )
            for identity, definition in definitions.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                    "VALUES(%s,%s,%s)",
                    (revision, identity, Jsonb({"native": definition})),
                )
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s)",
                (
                    local_etnop_daily.SETTING,
                    Jsonb({"enabled": True, "policy": local_etnop_daily.POLICY}),
                ),
            )
            db.execute(
                "INSERT INTO dungeon_context_policy_versions(route_key,policy_version,"
                "template_id,definition_id,max_level,min_level,difficulty_level,"
                "is_difficulty_available,can_increase_difficulty,"
                "is_competitive_cancelled,allowed_ids,provenance) "
                "VALUES('native_dungeon_90',3,91,90,0,0,2,true,true,false,'{}','Etnop final fixture') "
                "ON CONFLICT DO NOTHING"
            )

    def place(self, db, owner, map_id, instance_id, point):
        db.execute(
            "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s WHERE id=%s",
            (map_id, instance_id, *point, owner),
        )

    def final_fixture(self, db, account, owner, generation, party, created_at):
        db.execute("SET CONSTRAINTS ALL DEFERRED")
        instance = db.execute(
            "INSERT INTO dungeon_instances(party_id,party_revision,created_by_character_id,"
            "template_id,definition_id,entry_map_id,entry_object_id,entry_destination_id,"
            "start_map_id,status,ended_at,context_route_key,context_policy_version) "
            "VALUES(%s,1,%s,91,90,527,26842,2504,1086,'completed',%s,'native_dungeon_90',3) "
            "RETURNING instance_id",
            (party, owner, created_at),
        ).fetchone()["instance_id"]
        db.execute(
            "INSERT INTO dungeon_instance_members(instance_id,party_id,character_id,"
            "session_generation,party_revision,role) VALUES(%s,%s,%s,%s,1,'leader')",
            (instance, party, owner, generation),
        )
        rooms = [{"order": 1, "monsters": [{"ref_id": 44, "role": "boss"}]}]
        db.execute(
            "INSERT INTO dungeon_room_runs(instance_id,party_id,catalog_hash,rooms,current_room,status) "
            "VALUES(%s,%s,%s,%s,1,'completed')",
            (instance, party, "a" * 64, Jsonb(rooms)),
        )
        fight_id = db.execute(
            "INSERT INTO combat_fights(status,created_at) VALUES('finished',%s) RETURNING id",
            (created_at,),
        ).fetchone()["id"]
        db.execute(
            "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) "
            "VALUES(%s,%s,%s,0)",
            (fight_id, owner, account),
        )
        db.execute(
            "INSERT INTO dungeon_room_encounters(fight_id,instance_id,room_order,player_team,"
            "status,result_revision,result) "
            "VALUES(%s,%s,1,0,'victory',1,'{\"victory\":true,\"completed\":true}')",
            (fight_id, instance),
        )
        native = dungeon_difficulty.definition(db, 90)
        db.execute(
            "INSERT INTO dungeon_encounter_difficulties(fight_id,instance_id,selection_revision,snapshot) "
            "VALUES(%s,%s,1,%s)",
            (
                fight_id,
                instance,
                Jsonb(
                    dict(
                        schema_version=1,
                        instance_id=instance,
                        selection_revision=1,
                        profile_key=native["profile_key"],
                        stasis_level=2,
                        competitive=False,
                        competitive_max_level=0,
                        reward_rate_bp=10000,
                    )
                ),
            ),
        )
        self.place(db, owner, 1086, instance, (0, 0, 0))
        return SimpleNamespace(
            id=fight_id,
            phase="finished",
            winner=0,
            actors={
                owner: SimpleNamespace(
                    controlled=True, owner_id=account, team=0, effective_level=20
                ),
                -44: SimpleNamespace(controlled=False, team=1, hp=0),
            },
        )

    def accept(self, app, packets):
        state = app.state
        state.opcode = npc_world.INTERACTION_REQUEST
        state.body = struct.pack(">qq", NPC["actor_id"], NPC["action_ids"][0])
        self.assertTrue(local_etnop_daily.handle(app))
        self.assertEqual(state.npc_dialogue_session.node_id, 3165)
        state.opcode = npc_dialogue.CHOICE_REQUEST
        state.body = struct.pack(">ii", 3165, 7867)
        self.assertTrue(local_etnop_daily.handle(app))
        self.assertEqual(state.npc_dialogue_session.node_id, 3166)
        state.body = struct.pack(">ii", 3166, 7868)
        self.assertTrue(local_etnop_daily.handle(app))
        self.assertIsNone(state.npc_dialogue_session)
        self.assertIn(13312, [opcode for opcode, _ in packets])

    def test_seven_dated_native_offers_finals_and_actual_consumption(self):
        self.install_sources()
        now = [datetime(2026, 4, 4, 11, tzinfo=timezone.utc).timestamp()]
        self.store.clock = lambda: now[0]
        account = self.store.register("etnop-fleaster-owner", "isolated-test-password")[
            "id"
        ]
        owner = self.store.create_character(account, "Bell Tester")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        with self.store.connection() as db:
            db.execute("UPDATE characters SET level=20 WHERE id=%s", (owner,))
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (XP_BY_LEVEL[20], owner),
            )
            party = db.execute(
                "INSERT INTO player_parties(leader_id) VALUES(%s) RETURNING id",
                (owner,),
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO player_party_members(character_id,party_id) VALUES(%s,%s)",
                (owner, party),
            )
            # Setup only: the owner has already finished the independent fair hunt.
            state = storage.load_locked(db, owner)
            state["completed"] = sorted(set(state["completed"]) | {3299})
            state["completion_dates"]["3299"] = int(now[0] * 1000)
            storage.store(db, owner, state)

        outbound = []
        app = SimpleNamespace(
            state=SimpleNamespace(
                account_id=account,
                generation=generation,
                loaded=True,
                fight=None,
                spectator_session=None,
                bag_session=None,
                environment_ticket=None,
                npc_dialogue_session=None,
            ),
            runtime=SimpleNamespace(
                STORE=self.store,
                POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
                flush_positions=lambda **_: None,
            ),
            environment_blocked=lambda: False,
            publish_settled_quest_packets=outbound.extend,
        )
        clock = SimpleNamespace(time_ns=lambda: int(now[0] * 1_000_000_000))
        public_point = (7, -12, 0)
        with patch.object(lifecycle, "time", clock):
            for offset in range(7):
                now[0] = datetime(
                    2026, 4, 4 + offset, 11, tzinfo=timezone.utc
                ).timestamp()
                generation = self.store.begin_session(account)
                app.state.generation = generation
                self.store.select_character(account, generation, owner)
                with self.store.connection() as db:
                    self.place(db, owner, 527, 0, public_point)
                    app.state.character = self.store.character(account, owner, db)
                    active = npc_world.load_scene(
                        db, 527, 0, character=app.state.character, store=self.store
                    )
                    self.assertIn(NPC["actor_id"], [row["actor_id"] for row in active])
                outbound.clear()
                self.accept(app, outbound)
                now[0] += 60
                with self.store.connection() as db:
                    fight = self.final_fixture(
                        db, account, owner, generation, party, self.store.now()
                    )
                    character = self.store.character(account, owner, db)
                    original = [{"id": -44, "ref": 44}]
                    self.assertFalse(
                        service.settle(db, self.store, character, fight, original)[
                            "replay"
                        ]
                    )
                    self.assertTrue(
                        service.settle(db, self.store, character, fight, original)[
                            "replay"
                        ]
                    )
                    self.place(db, owner, 527, 0, public_point)
                    journal = storage.load_locked(db, owner)
                    self.assertEqual(journal["variables"]["514"], offset + 1)
                    self.assertEqual(2607 in journal["completed"], offset >= 2)
                    self.assertNotIn(2610, journal["completed"])

            with self.store.connection() as db:
                character = self.store.character(account, owner, db)
                before = Counter(
                    {
                        row["reference"]: row["quantity"]
                        for row in character["inventory_items"]
                    }
                )
                self.assertEqual(
                    {ref: before[ref] for ref in CHOCOLATES},
                    {ref: rule[2] for ref, rule in CHOCOLATES.items()},
                )
                health_policy.apply(db, character, character["max_hp"])
                character = self.store.character(account, owner, db)
                kama = next(
                    row
                    for row in character["inventory_items"]
                    if row["reference"] == 19313
                )
            with self.assertRaises(ValueError):
                use(
                    self.store,
                    account,
                    generation,
                    owner,
                    struct.pack(">qB", kama["uid"], 0),
                    expected_hp=character["hp"],
                    in_fight=False,
                )
            with self.store.connection() as db:
                self.assertEqual(
                    db.execute(
                        "SELECT quantity FROM inventory_items WHERE uid=%s",
                        (kama["uid"],),
                    ).fetchone()["quantity"],
                    10,
                )
                self.assertEqual(storage.load_locked(db, owner)["variables"]["560"], 0)
            for reference, (_, _, quantity, _) in CHOCOLATES.items():
                for _ in range(quantity):
                    with self.store.connection() as db:
                        character = self.store.character(account, owner, db)
                        if reference == 19313:
                            health_policy.apply(db, character, 1)
                            character = self.store.character(account, owner, db)
                        item = next(
                            row
                            for row in character["inventory_items"]
                            if row["reference"] == reference
                        )
                    result = use(
                        self.store,
                        account,
                        generation,
                        owner,
                        struct.pack(">qB", item["uid"], 0),
                        expected_hp=character["hp"],
                        in_fight=False,
                    )
                    self.assertTrue(result["applied"])
                    if reference == 19313:
                        self.assertGreater(result["healed"], 0)

            reopened = self.reopen()
            reopened.clock = self.store.clock
            selected = reopened.select_character(
                account, reopened.begin_session(account), owner
            )
            self.assertEqual(
                (
                    selected["map_id"],
                    selected["instance_id"],
                    selected["x"],
                    selected["y"],
                    selected["z"],
                ),
                (527, 0, *public_point),
            )
            self.assertFalse(
                any(
                    row["reference"] in CHOCOLATES
                    for row in selected["inventory_items"]
                )
            )
            self.assertEqual(
                Counter(
                    {
                        row["reference"]: row["quantity"]
                        for row in selected["inventory_items"]
                        if row["reference"] in (19297, 19309)
                    }
                ),
                {19297: 1, 19309: 7},
            )
            with reopened.connection() as db:
                journal = storage.load_locked(db, owner)
                self.assertTrue({2607, 2610, 3299} <= set(journal["completed"]))
                self.assertTrue(
                    {5170, 5176, *range(6968, 6973)} <= set(journal["objectives"])
                )
                self.assertEqual(
                    {
                        key: journal["variables"][key]
                        for key in ("514", "560", "561", "562", "563", "564")
                    },
                    {"514": 7, "560": 10, "561": 2, "562": 2, "563": 2, "564": 2},
                )
                rows = db.execute(
                    "SELECT reward_key,delivered_at IS NOT NULL AS delivered "
                    "FROM character_achievement_reward_outbox WHERE character_id=%s "
                    "AND achievement_id IN (2574,2607,2610)",
                    (owner,),
                ).fetchall()
                self.assertTrue(all(row["delivered"] for row in rows))
                self.assertEqual(
                    Counter(row["reward_key"] for row in rows),
                    {
                        "4130": 7,
                        "4151": 7,
                        "4144": 1,
                        "4154": 1,
                        **{f"chocolate:{ref}": 2 for ref in CHOCOLATES},
                    },
                )
                cycles = db.execute(
                    "SELECT count(*) n FROM character_recurring_mission_cycles WHERE character_id=%s "
                    "AND definition_id=2574 AND completed_at_ms IS NOT NULL",
                    (owner,),
                ).fetchone()["n"]
                self.assertEqual(cycles, 7)
                self.assertEqual(
                    sum(row[:2] == (7, 361) for row in cosmetics(db, account).items), 1
                )
                now[0] = datetime(2026, 4, 17, 10, tzinfo=timezone.utc).timestamp()
                expired = npc_world.load_scene(
                    db, 527, 0, character=selected, store=reopened
                )
                self.assertNotIn(NPC["actor_id"], [row["actor_id"] for row in expired])
