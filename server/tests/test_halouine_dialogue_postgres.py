"""Native Al Howin scene publication and authenticated packet dispatch."""

from contextlib import nullcontext
import struct
from types import SimpleNamespace

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb
from test_halouine_missions import DEFINITIONS, END, START
from test_npc_placements import decode_spawn
from wakfu_server import halouine_dialogue, npc_dialogue, npc_world, quest_inventory
from wakfu_server.achievements import storage
from wakfu_server.combat_geometry import prepare_geometry, reachable
from wakfu_server.combat_terrain import map_geometry
from wakfu_server.npc_approach_target import approach_cells


class HalouineDialoguePostgresTests(PostgresCase):
    def test_owner_talks_and_pays_only_during_the_installed_window(self):
        floor = prepare_geometry(map_geometry(527))
        public = reachable((57, 63, 0), floor.cells, floor.outgoing)
        for row in halouine_dialogue.PLACEMENTS.values():
            self.assertTrue(approach_cells(floor, row) & public)

        current_time = [END - 60]
        self.store.clock = lambda: current_time[0]
        account = self.store.register("halouine-dialogue-owner", "isolated-password")[
            "id"
        ]
        owner = self.store.create_character(account, "Autumn Hunter")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner)
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,%s)",
                (
                    "e" * 64,
                    Jsonb({"fixture": "Al Howin native definitions"}),
                    b"source",
                    len(DEFINITIONS),
                ),
            )
            for quest, definition in DEFINITIONS.items():
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) VALUES(%s,%s,%s)",
                    ("e" * 64, quest, Jsonb({"native": definition})),
                )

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
                POSITIONS=SimpleNamespace(
                    account_barrier=lambda selected: nullcontext()
                ),
                flush_positions=lambda **_kwargs: None,
            ),
            environment_blocked=lambda: False,
        )
        packets = []
        app.publish_settled_quest_packets = packets.extend

        def select_position(actor):
            row = halouine_dialogue.PLACEMENTS[actor]
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET level=10,map_id=527,instance_id=0,x=%s,y=%s,z=%s "
                    "WHERE id=%s",
                    (*[row[axis] for axis in "xyz"], owner),
                )
                app.state.character = self.store.character(account, owner, db)

        def scene():
            with self.store.connection() as db:
                return {
                    row["actor_id"]: row
                    for row in npc_world.load_scene(
                        db, 527, 0, character=app.state.character, store=self.store
                    )
                    if row["actor_id"] in halouine_dialogue.PLACEMENTS
                }

        def receive(opcode, body):
            app.state.opcode, app.state.body = opcode, body
            return halouine_dialogue.handle(app)

        def choose(node, choice):
            self.assertTrue(
                receive(npc_dialogue.CHOICE_REQUEST, struct.pack(">ii", node, choice))
            )

        select_position(halouine_dialogue.VILLAGER)
        current_time[0] = START
        self.assertEqual(scene(), {})
        with self.assertRaisesRegex(ValueError, "unavailable"):
            receive(13222, struct.pack(">qq", halouine_dialogue.VILLAGER, 239))
        current_time[0] = END - 60
        placed = scene()
        self.assertEqual(set(placed), set(halouine_dialogue.PLACEMENTS))
        self.assertEqual(
            decode_spawn(npc_world.spawn(placed[halouine_dialogue.VILLAGER]))[
                "masked_actions"
            ],
            [],
        )
        self.assertEqual(
            decode_spawn(npc_world.spawn(placed[halouine_dialogue.KATRINA]))[
                "masked_actions"
            ],
            [821],
        )
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.VILLAGER, 239))
        )
        self.assertEqual(
            packets[-1],
            (12969, struct.pack(">ibq", 1930, 2, halouine_dialogue.VILLAGER)),
        )
        choose(1930, 4147)
        self.assertIsNone(app.state.npc_dialogue_session)
        self.assertIn((13832, struct.pack(">qi", owner, 1373)), packets)

        select_position(halouine_dialogue.KATRINA)
        with self.assertRaisesRegex(ValueError, "unavailable"):
            receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 821))
        with self.assertRaisesRegex(ValueError, "unavailable"):
            receive(
                npc_dialogue.OPEN_REQUEST,
                struct.pack(">ibq", 4406, 2, halouine_dialogue.KATRINA),
            )
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
        )
        self.assertNotIn((2284, 10796), app.state.npc_dialogue_session.graph)
        choose(2284, 5487)
        self.assertEqual(packets[-1], (12218, struct.pack(">i", 2286)))
        choose(2286, 5500)
        with self.store.connection() as db:
            self.assertIn(1579, storage.load_locked(db, owner)["running"])
            self.assertIn(17690, quest_inventory.REFERENCES)
            db.execute(
                "INSERT INTO character_quest_items(character_id,reference,quantity) VALUES(%s,17690,6)",
                (owner,),
            )
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
        )

        current_time[0] = END
        self.assertEqual(scene(), {})
        with self.assertRaisesRegex(ValueError, "unavailable"):
            choose(2284, 5490)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT quantity FROM character_quest_items WHERE character_id=%s AND reference=17690",
                    (owner,),
                ).fetchone()["quantity"],
                6,
            )

        current_time[0] = END - 60
        choose(2284, 5490)
        self.assertIn((13832, struct.pack(">qi", owner, 2965)), packets)
        self.assertFalse(
            receive(npc_dialogue.CHOICE_REQUEST, struct.pack(">ii", 2284, 5490))
        )
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT quantity FROM character_quest_items WHERE character_id=%s AND reference=17690",
                    (owner,),
                ).fetchone()["quantity"],
                3,
            )
            self.assertIn(1579, storage.load_locked(db, owner)["completed"])
            self.assertIn(4289, storage.load_locked(db, owner)["running"])
            db.execute(
                "INSERT INTO character_quest_items(character_id,reference,quantity) VALUES(%s,26349,7)",
                (owner,),
            )

        for brief, node, accept, delivery, supplies, objective in (
            (5488, 2287, 5501, 5491, {17691: 3}, 2966),
            (5486, 2285, 5499, 5489, {17689: 10, 17695: 10, 17696: 10}, 2967),
        ):
            self.assertTrue(
                receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
            )
            choose(2284, brief)
            choose(node, accept)
            with self.store.connection() as db:
                for reference, quantity in supplies.items():
                    self.assertIn(reference, quest_inventory.REFERENCES)
                    db.execute(
                        "INSERT INTO character_quest_items"
                        "(character_id,reference,quantity) VALUES(%s,%s,%s)",
                        (owner, reference, quantity),
                    )
            self.assertTrue(
                receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
            )
            choose(2284, delivery)
            self.assertIn((13832, struct.pack(">qi", owner, objective)), packets)
            with self.store.connection() as db:
                self.assertIsNone(
                    db.execute(
                        "SELECT 1 FROM character_quest_items "
                        "WHERE character_id=%s AND reference=ANY(%s) AND quantity>0",
                        (owner, list(supplies)),
                    ).fetchone()
                )

        select_position(halouine_dialogue.CAPTIVE)
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.CAPTIVE, 1045))
        )
        self.assertNotIn((4407, 10799), app.state.npc_dialogue_session.graph)
        select_position(halouine_dialogue.KATRINA)
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
        )
        choose(2284, 10794)
        choose(4405, 10795)

        select_position(halouine_dialogue.CAPTIVE)
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.CAPTIVE, 1045))
        )
        choose(4407, 10799)
        choose(4408, 10801)
        choose(4409, 10803)

        select_position(halouine_dialogue.KATRINA)
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
        )
        self.assertEqual(
            packets[-1],
            (12969, struct.pack(">ibq", 4410, 2, halouine_dialogue.KATRINA)),
        )
        choose(4410, 10804)
        choose(4411, 10805)
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
        )
        self.assertNotIn((2284, 10808), app.state.npc_dialogue_session.graph)
        with self.store.connection() as db:
            db.execute(
                "UPDATE character_quest_items SET quantity=57 WHERE character_id=%s AND reference=26349",
                (owner,),
            )
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
        )
        choose(2284, 10808)
        choose(4413, 10807)
        for objective in (8916, 8918, 8919, 8920):
            self.assertIn((13832, struct.pack(">qi", owner, objective)), packets)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT quantity FROM character_quest_items WHERE character_id=%s AND reference=26349",
                    (owner,),
                ).fetchone()["quantity"],
                7,
            )
            self.assertIn(4289, storage.load_locked(db, owner)["completed"])
        self.assertTrue(
            receive(
                npc_dialogue.OPEN_REQUEST,
                struct.pack(">ibq", 2284, 2, halouine_dialogue.KATRINA),
            )
        )
        choose(2284, 10796)
        self.assertEqual(packets[-1], (12218, struct.pack(">i", 4406)))
        choose(4406, 10797)
        self.assertTrue(
            receive(13222, struct.pack(">qq", halouine_dialogue.KATRINA, 417))
        )
        choose(2284, 10798)
        self.assertIn((13832, struct.pack(">qi", owner, 8917)), packets)
        with self.store.connection() as db:
            self.assertEqual(
                db.execute(
                    "SELECT quantity FROM character_quest_items WHERE character_id=%s AND reference=26349",
                    (owner,),
                ).fetchone()["quantity"],
                2,
            )
            self.assertIn(4290, storage.load_locked(db, owner)["completed"])

        completed = [631, 1579, 1580, 1581, 4289, 4290]
        reopened = self.reopen()
        reopened.clock = self.store.clock
        next_generation = reopened.begin_session(account)
        reopened.select_character(account, next_generation, owner)
        with reopened.connection() as db:
            journal = storage.load_locked(db, owner)
            self.assertTrue(set(completed) <= set(journal["completed"]))
            rows = db.execute(
                "SELECT achievement_id,reward_key,delivered_at IS NOT NULL AS delivered "
                "FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=ANY(%s)",
                (owner, completed),
            ).fetchall()
            self.assertCountEqual(
                [
                    (row["achievement_id"], row["reward_key"], row["delivered"])
                    for row in rows
                ],
                [
                    (identity, str(reward["d"]), True)
                    for identity in completed
                    for reward in DEFINITIONS[identity]["cjK"]
                ],
            )
