"""Isolated seasonal dialogue, original victory counters and delivery receipts."""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
from types import SimpleNamespace
from unittest.mock import patch

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from wakfu_server import npc_dialogue, npc_world, quest_inventory, spring_dialogue
from wakfu_server.achievements import lifecycle, spring_missions, storage
from wakfu_server.achievements.service import _event
from wakfu_server.progression import level_xp


START = datetime(2026, 2, 17, 10, tzinfo=timezone.utc).timestamp()
DEFINITIONS = {
    int(identity): row
    for identity, row in json.loads(
        (
            Path(__file__).parent / "fixtures/spring_native_mission_definitions.json"
        ).read_bytes()
    ).items()
}


class SpringMissionPostgresTests(PostgresCase):
    def test_native_quests_advance_from_original_owned_fights_and_received_ingredients(
        self,
    ):
        now = [START + 60]
        self.store.clock = lambda: now[0]
        lifecycle_clock = patch.object(
            lifecycle,
            "time",
            SimpleNamespace(time_ns=lambda: int(now[0] * 1_000_000_000)),
        )
        lifecycle_clock.start()
        self.addCleanup(lifecycle_clock.stop)
        account = self.store.register("spring-owner", "isolated-password")["id"]
        owner = self.store.create_character(account, "Spring Hunter")["id"]
        generation = self.store.begin_session(account, ttl=200000)
        self.store.select_character(account, generation, owner)
        with self.store.connection() as db:
            db.execute("UPDATE characters SET level=10 WHERE id=%s", (owner,))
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
                "INSERT INTO world_dialogue_npcs "
                "(actor_id,reference_id,map_id,instance_id,x,y,z,direction,dialogue_root,action_ids,interaction_range,enabled,provenance) "
                "VALUES(%s,2542,546,0,-9,-6,3,0,2136,%s,3,true,%s)",
                (
                    spring_dialogue.DONALANGELO,
                    Jsonb([346]),
                    "native sewer provider fixture",
                ),
            )

        packets = []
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
            ),
            runtime=SimpleNamespace(
                STORE=self.store,
                POSITIONS=SimpleNamespace(account_barrier=lambda _: nullcontext()),
                flush_positions=lambda **_: None,
            ),
            environment_blocked=lambda: False,
            publish_settled_quest_packets=packets.extend,
        )

        def position(map_id, xyz):
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET map_id=%s,instance_id=0,x=%s,y=%s,z=%s WHERE id=%s",
                    (map_id, *xyz, owner),
                )
                app.state.character = self.store.character(account, owner, db)

        def receive(opcode, body):
            app.state.opcode, app.state.body = opcode, body
            self.assertTrue(spring_dialogue.handle(app))

        def choose(node, choice):
            receive(npc_dialogue.CHOICE_REQUEST, struct.pack(">ii", node, choice))

        def state():
            with self.store.connection() as db:
                return storage.load_locked(db, owner)

        def win(breeds, *, created=None, drop=None, delivered=True):
            with self.store.connection() as db:
                original = [
                    {"id": -i, "ref": breed} for i, breed in enumerate(breeds, 1)
                ]
                fight_id = db.execute(
                    "INSERT INTO combat_fights(status,created_at) VALUES('finished',to_timestamp(%s)) RETURNING id",
                    (now[0] if created is None else created,),
                ).fetchone()["id"]
                db.execute(
                    "INSERT INTO combat_fight_participants(fight_id,character_id,account_id,team) VALUES(%s,%s,%s,0)",
                    (fight_id, owner, account),
                )
                if drop:
                    db.execute(
                        "INSERT INTO fight_drop_awards(fight_id,character_id,account_id,generation,policy_version,snapshot,snapshot_sha256)"
                        "VALUES(%s,%s,%s,%s,1,'{}',%s)",
                        (fight_id, owner, account, generation, "a" * 64),
                    )
                    db.execute(
                        "INSERT INTO fight_drop_attempt_receipts "
                        "(fight_id,character_id,defeated_actor_id,monster_reference,drop_row_index,attempt_index,"
                        "item_reference,success,quantity,quantity_min,quantity_max,base_probability,raw_probability,"
                        "effective_probability,draw_numerator,quantity_draw_numerator,roll_count,native_roll_max,native_min_prospection)"
                        "VALUES(%s,%s,-1,%s,1,0,%s,true,1,1,1,0.1,0.1,0.1,0,0,1,1,0)",
                        (fight_id, owner, breeds[0], drop),
                    )
                    db.execute(
                        "INSERT INTO fight_drop_delivery_receipts "
                        "(fight_id,character_id,defeated_actor_id,drop_row_index,attempt_index,item_reference,"
                        "awarded_quantity,inventory_quantity,temporary_quantity) VALUES(%s,%s,-1,1,0,%s,1,%s,%s)",
                        (fight_id, owner, drop, int(delivered), int(not delivered)),
                    )
                    if delivered:
                        quest_inventory.grant(db, owner, drop, 1)
                fight = SimpleNamespace(
                    id=fight_id,
                    phase="finished",
                    winner=0,
                    actors={
                        owner: SimpleNamespace(
                            controlled=True, owner_id=account, team=0
                        ),
                        **{
                            row["id"]: SimpleNamespace(controlled=False, team=1, hp=0)
                            for row in original
                        },
                    },
                )
                current = self.store.character(account, owner, db)
                event = _event(db, current, fight, original)
                journal = storage.load_locked(db, owner)
                return spring_missions.settle_combat(
                    db, self.store, current, event, journal
                )

        position(527, (-86, -48, 0))
        with self.store.connection() as db:
            self.assertTrue(spring_missions.ready(db, self.store, app.state.character))
            self.assertIn(0, storage.load_locked(db, owner)["variables"].values())
            placed = [
                row
                for row in npc_world.load_scene(
                    db, 527, 0, character=app.state.character, store=self.store
                )
                if row["actor_id"] == spring_dialogue.KATRINA
            ]
            self.assertEqual([row["action_ids"] for row in placed], [[821]])
        receive(13222, struct.pack(">qq", spring_dialogue.KATRINA, 821))
        choose(3786, 9462)
        receive(13222, struct.pack(">qq", spring_dialogue.KATRINA, 821))
        choose(3786, 9467)
        self.assertEqual(win([2880, 2881, 2888]), [])
        self.assertEqual(win([2876], created=START + 30), [])
        for breeds in ([2876] * 5, [2877] * 5, [2869] * 8, [2869] * 8, [2869] * 4):
            now[0] += 1
            self.assertTrue(win(breeds), (breeds[0], state()))
        self.assertTrue({1710, 3101, 3102} <= set(state()["completed"]))
        self.assertIn(1711, state()["running"])
        first_cycle = {
            quest: spring_missions._daily_index(DEFINITIONS[quest], int(now[0] * 1000))
            for quest in (3101, 3102)
        }
        receive(13222, struct.pack(">qq", spring_dialogue.KATRINA, 821))
        self.assertNotIn((3786, 9462), app.state.npc_dialogue_session.graph)
        now[0] += 86400
        receive(13222, struct.pack(">qq", spring_dialogue.KATRINA, 821))
        choose(3786, 9462)
        self.assertEqual(state()["variables"]["548"], 0)
        self.assertNotIn(6481, state()["objectives"])

        position(546, (-9, -6, 3))
        with self.store.connection() as db:
            before = storage.load_locked(db, owner)
            before["completed"].append(1712)  # Master visit is outside this producer.
            storage.store(db, owner, before)
            quest_inventory.grant(db, owner, 18020, 1)
            quest_inventory.grant(db, owner, 18021, 1)
        receive(13222, struct.pack(">qq", spring_dialogue.DONALANGELO, 346))
        self.assertIn((2136, 5139), app.state.npc_dialogue_session.graph)
        choose(2136, 6011)
        choose(2525, 6084)
        self.assertIn(1727, state()["running"])
        self.assertFalse({3302, 3321}.intersection(state()["objectives"]))
        self.assertEqual(win([2876, 123]), [])
        self.assertEqual(win([2876], drop=18020, delivered=False), [])
        self.assertEqual(win([2876], drop=18020, created=now[0] - 1), [])
        now[0] += 1
        self.assertTrue(win([2876], drop=18020))
        self.assertTrue(win([123], drop=18021))
        self.assertIn(1728, state()["running"])
        self.assertTrue({3302, 3321} <= set(state()["objectives"]))
        receive(13222, struct.pack(">qq", spring_dialogue.DONALANGELO, 346))
        choose(2136, 6013)
        choose(2526, 6085)
        self.assertIn(1728, state()["completed"])
        self.assertIn(1714, state()["running"])
        reselected = self.store.select_character(account, generation, owner)
        self.assertEqual((reselected["map_id"], reselected["instance_id"]), (546, 0))
        self.assertTrue({1710, 1713, 1727, 1728, 3102} <= set(state()["completed"]))
        with self.store.connection() as db:
            items = {
                row["reference"]: row["quantity"]
                for row in quest_inventory.load(db, owner)
            }
            self.assertEqual(
                {key: items[key] for key in (18020, 18021, 18022)},
                {18020: 2, 18021: 1, 18022: 1},
            )
            self.assertEqual(
                db.execute(
                    "SELECT achievement_id,reward_key,cycle_key,delivered_at IS NOT NULL AS delivered "
                    "FROM character_achievement_reward_outbox WHERE character_id=%s ORDER BY achievement_id",
                    (owner,),
                ).fetchall(),
                [
                    dict(
                        achievement_id=quest,
                        reward_key=reward,
                        cycle_key=cycle,
                        delivered=True,
                    )
                    for quest, reward, cycle in (
                        (1710, "3024", "once"),
                        (1713, "3027", "once"),
                        (1727, "3028", "once"),
                        (1728, "3029", "once"),
                        (3101, "4873", f"cycle:{first_cycle[3101]}"),
                        (3102, "4874", f"cycle:{first_cycle[3102]}"),
                    )
                ],
            )
