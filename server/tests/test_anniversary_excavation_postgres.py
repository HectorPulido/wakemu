"""The historical Astrub dig uses actual facing, durable progress and one reward."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from postgres_case import PostgresCase
from psycopg.types.json import Jsonb

from wakfu_server import combat_geometry
from wakfu_server.achievements import anniversary_excavation as excavation, storage

DEFINITION = (
    Path(__file__).with_name("fixtures") / "native_anniversary_astrub_definition.json"
)
OPEN = datetime(2017, 2, 21, 10, tzinfo=timezone.utc)
CLOSE = datetime(2017, 3, 6, 10, tzinfo=timezone.utc)
APPROACHES = (
    ((-32, -157, 40), 7),
    ((-100, -104, 0), 1),
    ((47, 122, 0), 1),
    ((-178, -29, 0), 5),
    ((-94, 82, 0), 5),
)


class AnniversaryExcavationPostgresTests(PostgresCase):
    def test_all_astrub_deposits_use_historical_window_facing_and_once_reward(self):
        self.store.clock = lambda: OPEN.timestamp()
        account = self.store.register("anniversary-owner", "local-test-password")["id"]
        identity = self.store.create_character(account, "Anniversary Owner")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, identity)
        definition = json.loads(DEFINITION.read_bytes())
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,1)",
                (
                    excavation.DEFINITION_SHA256,
                    Jsonb({"fixture": excavation.DEFINITION_SHA256}),
                    DEFINITION.read_bytes(),
                ),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions "
                "(revision,definition_id,data) VALUES(%s,%s,%s)",
                (
                    excavation.DEFINITION_SHA256,
                    excavation.QUEST,
                    Jsonb({"native": definition}),
                ),
            )

        def at(when):
            nonlocal generation
            self.store.clock = lambda: when.timestamp()
            generation = self.store.begin_session(account)
            self.store.select_character(account, generation, identity)

        def pose(position, facing, *, map_id=527, instance_id=0):
            with self.store.connection() as db:
                db.execute(
                    "UPDATE characters SET map_id=%s,instance_id=%s,x=%s,y=%s,z=%s,direction=%s WHERE id=%s",
                    (map_id, instance_id, *position, facing, identity),
                )

        def dig(lease=None):
            with self.store.connection() as db:
                return excavation.dig(
                    db, self.store, account, lease or generation, identity
                )

        position, facing = APPROACHES[0]
        at(OPEN + timedelta(seconds=1))
        pose(position, facing)
        with self.assertRaisesRegex(ValueError, "excavation is closed"):
            dig()
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s)",
                (excavation.SETTING, Jsonb(True)),
            )
        for boundary in (OPEN, CLOSE):
            at(boundary)
            with self.assertRaisesRegex(ValueError, "excavation is closed"):
                dig()
        expired_generation = generation
        at(OPEN + timedelta(seconds=1))
        with self.assertRaises(ValueError):
            dig(expired_generation)
        pose(position, facing, map_id=235)
        with self.assertRaisesRegex(ValueError, "public Astrub"):
            dig()
        pose(position, 6)
        with self.assertRaisesRegex(ValueError, "Face an adjoining"):
            dig()
        pose((position[0], position[1], 39), facing)
        packets, message = dig()
        self.assertEqual(packets, [])
        self.assertIn("another elevation", message)
        pose((-31, -155, 40), 7)
        packets, message = dig()
        self.assertEqual(packets, [])
        self.assertEqual(message, "A nearby deposit lies north, mostly north-east.")

        geometry = combat_geometry.published_geometry(excavation.ASTRUB)
        city = (-22, 2, 0)
        connected = combat_geometry.reachable(city, geometry.cells, geometry.outgoing)
        connected &= combat_geometry.reachable(city, geometry.cells, geometry.incoming)
        for index, (position, facing) in enumerate(APPROACHES, 1):
            self.assertIn(position, connected)
            pose(position, facing)
            packets, message = dig()
            self.assertTrue(packets)
            self.assertIn(f"{index}/5", message)
            packets, message = dig()
            self.assertEqual(packets, [])
            self.assertIn("already", message)

        at(CLOSE - timedelta(seconds=1))
        self.assertIn("finished", dig()[1])
        with self.store.connection() as db:
            state = storage.load_locked(db, identity)
            self.assertIn(3245, state["completed"])
            self.assertNotIn(3245, state["running"])
            self.assertTrue(set(range(6791, 6796)).issubset(state["objectives"]))
            receipts = db.execute(
                "SELECT payload FROM character_achievement_events WHERE character_id=%s "
                "AND event_key LIKE 'anniversary-excavation-2017:%%'",
                (identity,),
            ).fetchall()
            self.assertEqual(
                {
                    tuple(row["payload"]["target"]): row["payload"]["objective_id"]
                    for row in receipts
                },
                excavation.EXCAVATIONS,
            )
            rewards = db.execute(
                "SELECT reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=3245",
                (identity,),
            ).fetchall()
            self.assertEqual([reward["reward_key"] for reward in rewards], ["5499"])
            self.assertIsNotNone(rewards[0]["delivered_at"])
            self.assertIsNotNone(
                db.execute(
                    "SELECT 1 FROM account_emote_knowledge WHERE account_id=%s AND emote_id=20067",
                    (account,),
                ).fetchone()
            )


class AnniversaryNationExcavationPostgresTests(PostgresCase):
    def test_five_current_regions_pay_distinct_rewards_and_summary_once(self):
        from struct import pack

        from protocol_codec import DIRECTIONS
        from wakfu_server import native_boats, world_orientation
        from wakfu_server.combat_inventory_date_conditions import (
            complete_owned_item_quantity,
        )
        from wakfu_server.combat_terrain import map_geometry
        from wakfu_server.cosmetic_store import load as cosmetics

        fixtures = DEFINITION.with_name("native_anniversary_nation_definitions.json")
        definitions = [
            json.loads(DEFINITION.read_bytes()),
            *json.loads(fixtures.read_bytes()),
        ]
        date = OPEN + timedelta(days=1)
        self.store.clock = lambda: date.timestamp()
        account = self.store.register("anniversary-tour", "local-test-password")["id"]
        identity = self.store.create_character(account, "Anniversary Tour")["id"]
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, identity)
        # The real native nation boat links require real level 40. The isolated
        # walking fixture supplies endpoints from the reviewed full Sm6 routes.
        native = json.dumps(definitions).encode()
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases "
                "(revision,source_sha256,source_export,definition_count) VALUES(%s,%s,%s,6)",
                (
                    excavation.SUMMARY_SHA256,
                    Jsonb({"fixture": excavation.SUMMARY_SHA256}),
                    native,
                ),
            )
            for definition in definitions:
                db.execute(
                    "INSERT INTO native_quest_metadata_definitions "
                    "(revision,definition_id,data) VALUES(%s,%s,%s)",
                    (
                        excavation.SUMMARY_SHA256,
                        definition["d"],
                        Jsonb({"native": definition}),
                    ),
                )
            db.execute(
                "INSERT INTO settings(name,value) VALUES(%s,%s)",
                (excavation.SETTING, Jsonb(True)),
            )
            db.execute(
                "UPDATE characters SET level=40,map_id=527,instance_id=0,x=-22,y=2,z=0 WHERE id=%s",
                (identity,),
            )

        def owner():
            return self.store.character(account, identity)

        def state():
            with self.store.connection() as db:
                return storage.load_locked(db, identity)

        def walk(point):
            current = owner()
            self.store.move(
                account,
                generation,
                identity,
                {axis: current[axis] for axis in "xyz"},
                dict(zip("xyz", point)),
            )

        def sail(source, destination, link, map_id, landing):
            current = owner()
            route = native_boats.resolve(
                current,
                pack(">qq", source, destination),
                source_allowed=lambda actor, endpoint: native_boats.admit_source(
                    self.store, account, generation, actor, endpoint
                ),
                geometry=map_geometry,
            )
            self.assertEqual(route["native_link_id"], link)
            self.assertEqual(
                route["destination"],
                dict(map_id=map_id, instance_id=0, **dict(zip("xyz", landing))),
            )
            saved = self.store.transition_map(
                account, generation, identity, current, route["destination"]
            )
            self.assertEqual((saved["map_id"], saved["instance_id"]), (map_id, 0))

        # Each ordinary boat landing is also an admitted return approach.
        # Dig poses are same-floor outgoing edges of the installed public maps.
        nations = (
            (
                1134,
                31317,
                807,
                (-59, -4, 6),
                (
                    ((-60, 0, 0), 3),
                    ((-51, -8, 0), 3),
                    ((-50, 15, 0), 1),
                    ((-25, 3, 0), 5),
                    ((-40, -24, 28), 7),
                ),
            ),
            (
                1137,
                31320,
                842,
                (-13, 21, -71),
                (
                    ((-10, 21, -77), 1),
                    ((-10, 6, -78), 3),
                    ((6, 12, -85), 1),
                    ((-28, 3, -78), 1),
                    ((2, -15, -60), 5),
                ),
            ),
            (
                1136,
                31319,
                841,
                (10, -80, -74),
                (
                    ((12, -77, -78), 1),
                    ((14, -66, -82), 3),
                    ((1, -69, -82), 3),
                    ((14, -46, -62), 1),
                    ((-16, -65, -82), 1),
                ),
            ),
            (
                1135,
                31318,
                843,
                (4, 61, -53),
                (
                    ((3, 65, -59), 3),
                    ((7, 54, -60), 1),
                    ((-4, 57, -60), 3),
                    ((26, 58, -60), 1),
                    ((7, 21, -60), 3),
                ),
            ),
        )
        astrub_dock = (94, 5, 6)
        routes = ((527, None, None, None, APPROACHES), *nations)
        for map_id, endpoint, link, landing, approaches in routes:
            with self.subTest(map_id=map_id):
                if endpoint is not None:
                    walk(astrub_dock)
                    sail(20236, endpoint, link, map_id, landing)
                route = excavation.ROUTES[map_id]
                floor = combat_geometry.published_geometry(map_id)
                for count, ((target, objective), (point, direction)) in enumerate(
                    zip(route.deposits().items(), approaches, strict=True), 1
                ):
                    _, dx, dy = DIRECTIONS[direction]
                    self.assertEqual(target, (point[0] + dx, point[1] + dy, point[2]))
                    self.assertIn(target, floor.outgoing.get(point, ()))
                    walk(point)
                    world_orientation.save(
                        self.store,
                        account,
                        generation,
                        identity,
                        direction,
                        outside=True,
                    )
                    with self.store.connection() as db:
                        if (route.quest_id, count) == (3249, 5):
                            before = storage.load_locked(db, identity)
                            self.assertNotIn(3250, before["completed"])
                            # Even a journal claiming the fifth region is
                            # insufficient without this owner's final deposit.
                            before["completed"].append(3249)
                            self.assertEqual(
                                excavation._summary(
                                    db,
                                    self.store,
                                    owner(),
                                    before,
                                    int(date.timestamp() * 1000),
                                ),
                                [],
                            )
                        packets, message = excavation.dig(
                            db, self.store, account, generation, identity
                        )
                        self.assertTrue(packets)
                        self.assertIn(f"{count}/5", message)
                    self.assertIn(objective, state()["objectives"])
                    self.assertEqual(route.quest_id in state()["completed"], count == 5)
                    self.assertEqual(
                        3250 in state()["completed"],
                        (route.quest_id, count) == (3249, 5),
                    )
                with self.store.connection() as db:
                    self.assertEqual(
                        excavation.dig(db, self.store, account, generation, identity)[
                            0
                        ],
                        [],
                    )
                if endpoint is not None:
                    walk(landing)
                    sail(endpoint, 20236, link, 527, astrub_dock)

        generation = self.store.begin_session(account)
        selected = self.store.select_character(account, generation, identity)
        self.assertEqual((selected["map_id"], selected["instance_id"]), (527, 0))
        self.assertEqual(complete_owned_item_quantity(selected, (21184,)), 1)
        self.assertTrue(set(range(6791, 6821)).issubset(state()["objectives"]))
        self.assertTrue(set(range(3245, 3251)).issubset(state()["completed"]))
        with self.store.connection() as db:
            rewards = db.execute(
                "SELECT achievement_id,reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id BETWEEN 3245 AND 3250 ORDER BY achievement_id",
                (identity,),
            ).fetchall()
            self.assertEqual(
                [(row["achievement_id"], row["reward_key"]) for row in rewards],
                [
                    (3245, "5499"),
                    (3246, "5501"),
                    (3247, "5502"),
                    (3248, "5503"),
                    (3249, "5504"),
                    (3250, "5500"),
                ],
            )
            self.assertTrue(all(row["delivered_at"] is not None for row in rewards))
            self.assertEqual(
                {item[1] for item in cosmetics(db, account).items if item[0] == 7}
                & set(range(452, 456)),
                set(range(452, 456)),
            )
            event = db.execute(
                "SELECT payload FROM character_achievement_events "
                "WHERE character_id=%s AND event_key='anniversary-excavation-2017:summary'",
                (identity,),
            ).fetchone()["payload"]
            self.assertEqual(
                set(event["earned_deposits"]),
                {f"anniversary-excavation-2017:{i}" for i in range(6791, 6816)},
            )
