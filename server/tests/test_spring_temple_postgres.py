"""Exercise Spring entry, owned side groups and terminal outbox settlement."""

from contextlib import nullcontext
import struct
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
import test_dungeon_progression
from test_spring_missions_postgres import DEFINITIONS, START
from wakfu_server import (
    dungeon_instances,
    dungeon_transport,
    npc_dialogue,
    npc_world,
    quest_inventory,
)
from wakfu_server.achievements import lifecycle, spring_temple as temple, storage
from wakfu_server.achievements.service import _event
from wakfu_server.combat_group_store import PersistentGroups
from wakfu_server.progression import level_xp


class SpringTemplePostgresTests(PostgresCase):
    player = test_dungeon_progression.DungeonProgressionPostgresTests.player
    make_fight = test_dungeon_progression.DungeonProgressionPostgresTests.make_fight

    def test_admission_master_and_petard_retain_separate_owner_proofs(self):
        now = [START + 60]
        self.store.clock = lambda: now[0]
        clock = patch.object(
            lifecycle, "time", SimpleNamespace(time_ns=lambda: int(now[0] * 1e9))
        )
        clock.start()
        self.addCleanup(clock.stop)
        player = self.player()
        owner, account, generation = (
            player["character"]["id"],
            player["account"],
            player["generation"],
        )
        route = dungeon_instances.EntryRoute(
            temple.ROUTE,
            1000747,
            1000747,
            *temple.ENTRY,
            temple.MAP,
            "",
            native_template_id=-1,
        )
        registry = patch.dict(dungeon_instances._ROUTES, {temple.ROUTE: route})
        registry.start()
        self.addCleanup(registry.stop)
        with self.store.connection() as db:
            db.execute(
                "UPDATE characters SET map_id=546,x=48,y=1,z=0,level=10 WHERE id=%s",
                (owner,),
            )
            db.execute(
                "UPDATE character_progression SET xp=%s WHERE character_id=%s",
                (level_xp(10), owner),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_releases(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,%s)",
                (
                    "e" * 64,
                    Jsonb({"fixture": "installed Spring"}),
                    b"source",
                    len(DEFINITIONS),
                ),
            )
            for quest, definition in DEFINITIONS.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,%s,%s)",
                    ("e" * 64, quest, Jsonb({"native": definition})),
                )
            db.execute(
                "INSERT INTO dungeon_context_policy_versions(route_key,policy_version,template_id,definition_id,"
                "max_level,min_level,difficulty_level,is_difficulty_available,can_increase_difficulty,"
                "is_competitive_cancelled,allowed_ids,provenance) VALUES(%s,1,%s,%s,0,0,2,false,false,false,%s,%s)",
                (
                    route.key,
                    route.template_id,
                    route.definition_id,
                    [],
                    "Spring owned route fixture",
                ),
            )
            db.execute(
                "INSERT INTO dungeon_context_active_policies(route_key,policy_version) VALUES(%s,1)",
                (route.key,),
            )
            state = storage.load_locked(db, owner)
            state["completed"].append(1710)
            state["running"].append(1711)
            storage.store(db, owner, state)

        visit = dungeon_transport.enter(
            self.store,
            account,
            generation,
            owner,
            546,
            struct.pack(">qiBi", 21367, 1460, 0, 2),
            criterion_allowed=lambda _character, criterion: criterion == "",
            source_allowed=lambda character, source: source["id"] == 21367
            and tuple(character[axis] for axis in "xyz") == (48, 1, 0),
        )
        instance = visit["instance_id"]
        groups, packets = PersistentGroups(self.store), []
        app = SimpleNamespace(
            state=SimpleNamespace(
                account_id=account,
                generation=generation,
                character=None,
                loaded=True,
                npc_dialogue_session=None,
                fight=None,
                spectator_session=None,
                bag_session=None,
                environment_ticket=None,
                connection=None,
                service=None,
            ),
            runtime=SimpleNamespace(
                STORE=self.store,
                COMBAT_GROUPS=groups,
                POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
                flush_positions=lambda **_: None,
                send=lambda _connection, _service, *packet: packets.append(packet),
            ),
            environment_blocked=lambda: False,
            publish_settled_quest_packets=packets.extend,
        )

        def position(xyz):
            # Walk/stair positions, with the real private entry/membership retained.
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET (x,y,z)=(%s,%s,%s) WHERE id=%s",
                    (*xyz, owner),
                )
                app.state.character = self.store.character(account, owner, db)

        def receive(opcode, body):
            app.state.opcode, app.state.body = opcode, body
            self.assertTrue(temple.handle(app))

        def interact(actor, action):
            receive(npc_world.INTERACTION_REQUEST, struct.pack(">qq", actor, action))

        def win(breed):
            (group,) = [
                group
                for group in groups.available(747, instance)
                if [monster["ref"] for monster in group["members"]] == [breed]
            ]
            key, members = group["key"], group["members"]
            identity = members[0]["id"]
            self.assertEqual(
                struct.unpack_from(">q", app.state.pending_guardian_attack), (identity,)
            )
            fight_id = self.make_fight(player)
            with self.store.connection() as db:
                character = self.store.character(account, owner, db)
                self.assertIsNone(
                    temple.owner_group(
                        db, self.store, character, generation, [{"ref": 3249}], key
                    )
                )
                with self.assertRaisesRegex(ValueError, "authorization"):
                    temple.owner_group(
                        db, self.store, character, "wrong-session", members, key
                    )
                temple.bind_fight(
                    db, self.store, character, generation, fight_id, members, key
                )
                db.execute(
                    "UPDATE combat_groups SET status='defeated' WHERE (map_id,instance_id,group_id)=(%s,%s,%s)",
                    key,
                )
                db.execute(
                    "UPDATE combat_fights SET status='finished' WHERE id=%s",
                    (fight_id,),
                )
                fight = SimpleNamespace(
                    id=fight_id,
                    phase="finished",
                    winner=0,
                    actors={
                        owner: SimpleNamespace(
                            controlled=True, owner_id=account, team=0
                        ),
                        identity: SimpleNamespace(controlled=False, team=1, hp=0),
                    },
                )
                event = _event(db, character, fight, members)
                self.assertEqual(
                    temple.settle(
                        db,
                        self.store,
                        character,
                        dict(event, original_monsters=[[-1, breed]]),
                    ),
                    [],
                )
                self.assertTrue(temple.settle(db, self.store, character, event))
                self.assertEqual(temple.settle(db, self.store, character, event), [])

        with self.store.connection() as db:
            journal = storage.load_locked(db, owner)
            self.assertIn(1711, journal["completed"])
            self.assertIn(1712, journal["running"])
            self.assertTrue(
                db.execute(
                    "SELECT mission_packets FROM dungeon_transition_outbox WHERE instance_id=%s",
                    (instance,),
                ).fetchone()["mission_packets"]
            )

        position((-4, -2, 0))
        with self.assertRaisesRegex(ValueError, "nearby"):
            interact(temple.MASTER_ACTOR, temple.SPEAK_MASTER)
        interact(temple.MASTER_ACTOR, temple.START_MASTER)
        win(temple.MASTER)
        with self.store.connection() as db:
            journal = storage.load_locked(db, owner)
            self.assertIn(3246, journal["objectives"])
            self.assertNotIn(1712, journal["completed"])

        position((-122, -8, 0))
        interact(temple.MASTER_ACTOR, temple.SPEAK_MASTER)
        receive(npc_dialogue.CHOICE_REQUEST, struct.pack(">ii", 2527, 6086))
        with self.store.connection() as db:
            journal = storage.load_locked(db, owner)
            self.assertIn(1712, journal["completed"])
            self.assertIn(1713, journal["running"])
            # Donalangelo's native producer is exercised independently.
            journal["completed"].extend((1713, 1727, 1728))
            journal["running"].remove(1713)
            journal["running"].append(1714)
            storage.store(db, owner, journal)

        position((-118, -8, 0))
        with self.assertRaisesRegex(ValueError, "Eternal Firecracker"):
            interact(temple.ABOMINATION_ACTOR, temple.USE_PETARD)
        with self.store.connection() as db:
            quest_inventory.grant(db, owner, 18022, 1)
        interact(temple.ABOMINATION_ACTOR, temple.USE_PETARD)
        win(temple.ABOMINATION)
        app.state.character = self.store.select_character(account, generation, owner)
        self.assertEqual(app.state.character["instance_id"], instance)
        self.assertEqual(quest_inventory.quantity(app.state.character, (18022,)), 1)
        with self.store.connection() as db:
            self.assertIn(1714, storage.load_locked(db, owner)["completed"])
            receipts = db.execute(
                "SELECT achievement_id,reward_key,cycle_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox WHERE character_id=%s "
                "ORDER BY achievement_id,reward_key",
                (owner,),
            ).fetchall()
            self.assertEqual(
                [
                    (
                        r["achievement_id"],
                        r["reward_key"],
                        r["cycle_key"],
                        r["delivered"],
                    )
                    for r in receipts
                ],
                [
                    (1711, "3025", "once", True),
                    (1712, "3026", "once", True),
                    (1714, "3023", "once", True),
                    (1714, "3030", "once", True),
                ],
            )
