import json
import struct
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from psycopg.types.json import Jsonb

from wakfu_server.achievements import (
    interactive_missions,
    mission_toolkit,
    mission_toolkit_contract,
    mission_toolkit_planner,
    mission_progress,
    neo_intro_5609,
    storage,
)
from wakfu_server.achievements import native_transport_objectives
from wakfu_server.maps import dungeon_criteria
from postgres_case import PostgresCase


ROOT = Path(__file__).resolve().parents[2]
PROFILE = json.loads(
    (
        ROOT
        / "server/wakfu_server/achievements/mission_profiles/neo-introduction-5609.json"
    ).read_text()
)
NATIVE = json.loads(
    (ROOT / ".runtime/quest-extraction/native-quest-definitions.json").read_text()
)
DEFINITIONS = {row["d"]: row for row in NATIVE["definitions"]}


class NeoIntroduction5609Tests(PostgresCase):
    def setUp(self):
        super().setUp()
        mission_toolkit_contract.validate(PROFILE, DEFINITIONS)

    def set_mode(self, enabled):
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO settings(name,value) VALUES ('dungeon_server_mode',%s) "
                "ON CONFLICT(name) DO UPDATE SET value=EXCLUDED.value",
                (Jsonb({"version": 1, "is_neo_server": enabled}),),
            )

    def test_profile_tracks_native_stages_without_reusing_dialogue_choice_ids(self):
        definition = DEFINITIONS[5609]
        self.assertIn("IsNeoServer()", definition["cjI"])
        self.assertIn("GetRealLevel() >= 12", definition["cjI"])
        objectives = {row["d"] for row in definition["cjJ"]}
        self.assertTrue({11563, 11564, 11565} <= objectives)
        bindings = {row["objective_id"]: row for row in PROFILE["bindings"]}
        self.assertEqual(set(bindings), {11563, 11564})
        self.assertEqual(set(bindings[11563]["maps"]), {527, 1134, 1135, 1136})
        self.assertEqual(
            bindings[11564]["event"], {"kind": "neo_hq_entered", "reference": 4741}
        )
        self.assertTrue(all(row.get("scoped_neo_intro") for row in bindings.values()))
        self.assertEqual(PROFILE["activations"][0]["quest_id"], 5609)
        self.assertTrue(PROFILE["activations"][0]["scoped_neo_intro"])
        self.assertNotIn("15283", json.dumps(PROFILE))
        self.assertNotIn("15292", json.dumps(PROFILE))
        interaction = json.loads(
            (
                ROOT
                / "server/wakfu_server/achievements/quest_interactions/neo-introduction-5609.json"
            ).read_text()
        )["bindings"][0]
        self.assertEqual(
            (
                interaction["map_id"],
                interaction["object_id"],
                interaction["objective_id"],
            ),
            (1464, 35518, 11565),
        )
        self.assertNotIn("IsNeoServer()", interaction["native_criterion"])
        self.assertIn(
            "IsAchievementObjectiveComplete(11564)", interaction["native_criterion"]
        )

    def test_ship_approach_requires_exact_native_endpoint_entry(self):
        for map_id, position in neo_intro_5609.SHIP_OBJECT_POSITIONS.items():
            self.assertEqual(
                neo_intro_5609.ship_approach(
                    map_id,
                    [
                        dict(zip("xyz", (position[0] - 1, position[1], position[2]))),
                        dict(zip("xyz", position)),
                    ],
                ),
                position,
            )
            self.assertIsNone(
                neo_intro_5609.ship_approach(
                    map_id,
                    [dict(zip("xyz", position)), dict(zip("xyz", position))],
                )
            )
        self.assertIsNone(
            neo_intro_5609.ship_approach(1137, [dict(zip("xyz", (-28, -115, 40)))])
        )

    def test_native_ship_action_builds_only_the_public_hq_passage(self):
        for map_id, (object_id, _marker) in neo_intro_5609.SHIP_OBJECTS.items():
            position = neo_intro_5609.SHIP_BOARD_APPROACHES[map_id]
            character = {
                "map_id": map_id,
                "instance_id": 0,
                "x": position[0],
                "y": position[1],
                "z": position[2],
            }
            route = neo_intro_5609.ship_board_route(
                character, struct.pack(">qHH", object_id, 0, 0)
            )
            self.assertTrue(route["authored_neo_ship_passage"])
            self.assertEqual(
                route["destination"],
                {
                    "map_id": 1461,
                    "instance_id": 0,
                    "x": -3,
                    "y": -3,
                    "z": -8,
                },
            )
            self.assertEqual(route["source_map"], map_id)
            self.assertIsNone(
                neo_intro_5609.ship_board_route(
                    character, struct.pack(">qHH", object_id, 1, 0)
                )
            )
            self.assertIsNone(
                neo_intro_5609.ship_board_route(
                    {**character, "x": position[0] + 5},
                    struct.pack(">qHH", object_id, 0, 0),
                )
            )
        from wakfu_server.combat_geometry import published_geometry

        for map_id in (1135, 1137):
            marker = neo_intro_5609.SHIP_OBJECTS[map_id][1]
            approach = neo_intro_5609.SHIP_BOARD_APPROACHES[map_id]
            geometry = published_geometry(map_id)
            self.assertNotIn(marker, geometry.cells)
            self.assertIn(approach, geometry.cells)
            self.assertTrue(
                neo_intro_5609._has_graph_neighbor(approach, geometry.edges)
            )
            self.assertIsNone(
                neo_intro_5609.ship_board_route(
                    {
                        "map_id": map_id,
                        "instance_id": 0,
                        "x": marker[0],
                        "y": marker[1],
                        "z": marker[2],
                    },
                    struct.pack(">qHH", neo_intro_5609.SHIP_OBJECTS[map_id][0], 0, 0),
                )
            )
        self.assertTrue(neo_intro_5609.verified_sources())
        from wakfu_server import generic_transports

        return_route = generic_transports.resolve(
            {"map_id": 1464, "instance_id": 0, "x": 1, "y": -6, "z": 0},
            struct.pack(">qiBi", 35322, 4742, 0, 2),
            source_allowed=lambda *_: True,
        )
        self.assertEqual(
            tuple(
                return_route["destination"][key] for key in ("map_id", "x", "y", "z")
            ),
            (1461, -3, -3, -8),
        )

    def test_exact_hq_reply_marker_is_selected_owner_interaction(self):
        body = struct.pack(">qHH", 35518, 0, 0)
        self.assertTrue(
            neo_intro_5609.recognizes_hq_reply(
                {"id": 1, "map_id": 1464, "instance_id": 0}, body
            )
        )
        self.assertFalse(
            neo_intro_5609.recognizes_hq_reply(
                {"id": 1, "map_id": 1464, "instance_id": 1}, body
            )
        )
        self.assertFalse(
            neo_intro_5609.recognizes_hq_reply(
                {"id": 1, "map_id": 1464, "instance_id": 0},
                struct.pack(">qHH", 15292, 0, 0),
            )
        )

    def test_hq_receipt_requires_exact_committed_route_and_neo_mode(self):
        character = {"id": 1, "map_id": 1464, "instance_id": 0}
        self.set_mode(False)
        with self.store.connection() as db, patch(
            "wakfu_server.achievements.mission_toolkit.settle", return_value=["settled"]
        ) as settle:
            self.assertEqual(
                neo_intro_5609.settle(
                    db,
                    self.store,
                    character,
                    token="ordinary",
                    kind="neo_hq_entered",
                    reference=4741,
                ),
                [],
            )
            settle.assert_not_called()
        self.assertFalse(dungeon_criteria.is_neo_server(self.store))

        self.set_mode(True)
        with self.store.connection() as db, patch(
            "wakfu_server.achievements.mission_toolkit.settle", return_value=["settled"]
        ) as settle:
            self.assertEqual(
                neo_intro_5609.settle(
                    db,
                    self.store,
                    character,
                    token="neo-entry",
                    kind="neo_hq_entered",
                    reference=4741,
                ),
                ["settled"],
            )
            settle.assert_called_once_with(
                db,
                self.store,
                character,
                token="neo-entry",
                kind="neo_hq_entered",
                reference=4741,
                only_profile=neo_intro_5609.PROFILE,
            )
        self.assertTrue(dungeon_criteria.is_neo_server(self.store))

    def test_scoped_enrollment_only_overrides_exact_intro_for_named_owner(self):
        self.set_mode(False)
        owner = {"id": 21, "account_id": 12, "level": 12}
        revision = "a" * 64
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,1)",
                (revision, Jsonb({"fixture": "scoped-neo-intro"}), b"neo intro"),
            )
            db.execute(
                "INSERT INTO settings(name,value) VALUES ('local_neo_raid_v1',%s)",
                (
                    Jsonb(
                        {
                            "version": 1,
                            "revision": revision,
                            "unlocked": 0,
                            "owners": [[12, 21]],
                            "routes": [],
                        }
                    ),
                ),
            )
        criterion = "IsNeoServer()\nand GetRealLevel() >= 12"
        self.assertFalse(
            dungeon_criteria.evaluate(self.store, criterion, character=owner)
        )
        self.assertTrue(
            dungeon_criteria.evaluate(
                self.store, criterion, character=owner, scoped_neo_intro=True
            )
        )
        self.assertFalse(
            dungeon_criteria.evaluate(
                self.store,
                "IsNeoServer() and GetRealLevel() >= 11",
                character=owner,
                scoped_neo_intro=True,
            )
        )
        self.assertFalse(
            dungeon_criteria.evaluate(
                self.store,
                criterion,
                character={**owner, "level": 11},
                scoped_neo_intro=True,
            )
        )
        with self.store.connection() as db:
            self.assertEqual(neo_intro_5609.access(db, self.store, owner), (True, True))
            self.assertEqual(
                neo_intro_5609.access(
                    db, self.store, {"id": 22, "account_id": 12, "level": 12}
                ),
                (False, False),
            )

    def test_scoped_ship_walk_opens_and_advances_only_5609(self):
        self.set_mode(False)
        revision = "b" * 64
        account, owner_id = 12, 21
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,1)",
                (revision, Jsonb({"fixture": "scoped-neo-intro"}), b"neo intro"),
            )
            db.execute(
                "INSERT INTO settings(name,value) VALUES ('local_neo_raid_v1',%s)",
                (
                    Jsonb(
                        {
                            "version": 1,
                            "revision": revision,
                            "unlocked": 0,
                            "owners": [[account, owner_id]],
                            "routes": [],
                        }
                    ),
                ),
            )
        native = DEFINITIONS[5609]
        before = {
            "variables": {},
            "tracking": [],
            "recent": [],
            "completion_dates": {},
            "running": [],
            "completed": [],
            "objectives": [],
            "active": [],
            "active_periods": {},
            "active_unknown": [],
        }
        after, intents, objectives, completed = mission_toolkit_planner.plan(
            before,
            {5609: native},
            PROFILE,
            {"kind": "world_walk_checkpoint", "reference": 11563, "quantity": 1},
            character={
                "id": owner_id,
                "account_id": account,
                "level": 12,
                "map_id": 527,
                "instance_id": 0,
            },
            store=self.store,
            now_ms=0,
        )
        self.assertIn(5609, after["running"])
        self.assertIn(11563, after["objectives"])
        self.assertEqual(objectives, [11563])
        self.assertEqual((intents, completed), ([], []))
        hq, _, hq_objectives, _ = mission_toolkit_planner.plan(
            after,
            {5609: native},
            PROFILE,
            {"kind": "neo_hq_entered", "reference": 4741, "quantity": 1},
            character={
                "id": owner_id,
                "account_id": account,
                "level": 12,
                "map_id": 1464,
                "instance_id": 0,
            },
            store=self.store,
            now_ms=0,
        )
        self.assertIn(11564, hq["objectives"])
        self.assertEqual(hq_objectives, [11564])
        (
            joined,
            rewards,
            final_objectives,
            final_completed,
        ) = mission_progress.advance_objective(
            hq,
            native,
            11565,
            character={
                "id": owner_id,
                "account_id": account,
                "level": 12,
                "map_id": 1464,
                "instance_id": 0,
            },
            store=self.store,
            now_ms=0,
            scoped_neo_intro=True,
        )
        self.assertIn(5609, joined["completed"])
        self.assertEqual(final_objectives, [11565])
        self.assertEqual(final_completed, [5609])
        self.assertEqual([reward["d"] for _, reward in rewards], [10422, 10483, 10484])
        denied, _, denied_objectives, _ = mission_toolkit_planner.plan(
            before,
            {5609: native},
            PROFILE,
            {"kind": "world_walk_checkpoint", "reference": 11563, "quantity": 1},
            character={
                "id": owner_id + 1,
                "account_id": account,
                "level": 12,
                "map_id": 527,
                "instance_id": 0,
            },
            store=self.store,
            now_ms=0,
        )
        self.assertNotIn(5609, denied["running"])
        self.assertNotIn(11563, denied["objectives"])
        self.assertEqual(denied_objectives, [])

    def test_scoped_intro_delivers_native_rewards_once_and_survives_reselect(self):
        self.set_mode(False)
        account = self.store.register("neo-reward-owner", "isolated-password")["id"]
        owner = self.store.create_character(account, "Neo Reward Owner")
        generation = self.store.begin_session(account)
        self.store.select_character(account, generation, owner["id"])
        revision = "c" * 64
        native = DEFINITIONS[5609]
        binding = json.loads(
            (
                ROOT
                / "server/wakfu_server/achievements/quest_interactions/neo-introduction-5609.json"
            ).read_text()
        )["bindings"][0]
        with self.store.connection() as db:
            db.execute(
                "INSERT INTO native_quest_metadata_releases"
                "(revision,source_sha256,source_export,definition_count) "
                "VALUES(%s,%s,%s,1)",
                (revision, Jsonb({"fixture": "neo-intro"}), b"neo intro"),
            )
            db.execute(
                "INSERT INTO native_quest_metadata_definitions(revision,definition_id,data) "
                "VALUES(%s,5609,%s)",
                (revision, Jsonb({"native": native})),
            )
            mission_toolkit.install(db, PROFILE, activate=True)
            db.execute(
                "INSERT INTO settings(name,value) VALUES ('local_neo_raid_v1',%s)",
                (
                    Jsonb(
                        {
                            "version": 1,
                            "revision": revision,
                            "unlocked": 0,
                            "owners": [[account, owner["id"]]],
                            "routes": [],
                        }
                    ),
                ),
            )
            db.execute(
                "UPDATE characters SET level=12,map_id=1135,instance_id=0,x=-16,y=44,z=-60 "
                "WHERE id=%s",
                (owner["id"],),
            )
            db.execute(
                "INSERT INTO quest_interactive_bindings "
                "(map_id,object_id,action_id,parameter,x,y,z,object_type,max_distance,"
                "required_item,required_quantity,quest_id,objective_id,revision,evidence,"
                "script_id,approach_cells,native_criterion,native_effect_reference) "
                "VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    binding["map_id"],
                    binding["object_id"],
                    binding["action_id"],
                    binding["parameter"],
                    binding["x"],
                    binding["y"],
                    binding["z"],
                    binding["object_type"],
                    binding["max_distance"],
                    binding["required_item"],
                    binding["required_quantity"],
                    binding["quest_id"],
                    binding["objective_id"],
                    revision,
                    binding["evidence"],
                    binding["script_id"],
                    binding["approach_cells"],
                    binding["native_criterion"],
                    binding["native_effect_reference"],
                ),
            )

        # A scoped owner cannot board before the native visit objective is
        # recorded; use the alternative 1135 approach for the positive route.
        with self.store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
            self.store.lock_character(
                db, account, generation, owner["id"], selected=True
            )
            actual = self.store.character(account, owner["id"], db)
            route = neo_intro_5609.ship_board_route(
                actual, struct.pack(">qHH", 35493, 0, 0)
            )
            with self.assertRaisesRegex(ValueError, "Visit a marked ship"):
                neo_intro_5609.authorize_ship_board(
                    db, self.store, actual, actual, route
                )
        # Exercise the application's selected-owner walk hook before any
        # 5609 acceptance exists, then use the actual ship and HQ routes.
        with self.store.connection() as db:
            actual = self.store.character(account, owner["id"], db)
            self.assertNotIn(5609, storage.load_locked(db, owner["id"])["running"])
        published = []
        app = SimpleNamespace(
            state=SimpleNamespace(
                character=actual, account_id=account, generation=generation
            ),
            runtime=SimpleNamespace(
                POSITIONS=SimpleNamespace(
                    account_barrier=lambda _account: nullcontext()
                ),
                flush_positions=lambda **_kwargs: None,
                STORE=self.store,
            ),
            environment_blocked=lambda: False,
            publish_settled_quest_packets=published.extend,
        )
        neo_intro_5609.handle_walk(
            app, [dict(x=-15, y=44, z=-60), dict(x=-16, y=44, z=-60)]
        )
        self.assertTrue(published)
        with self.store.connection() as db:
            ship_landing = self.store.character(account, owner["id"], db)
        route = neo_intro_5609.ship_board_route(
            ship_landing, struct.pack(">qHH", 35493, 0, 0)
        )
        self.assertIsNotNone(route)
        from wakfu_server.maps import mission_transport

        boarded, _ = mission_transport.transition(
            self.store,
            account,
            generation,
            ship_landing,
            route,
            native_zaap=False,
            authorize=neo_intro_5609.authorize_ship_board,
        )
        self.assertEqual(
            (
                boarded["map_id"],
                boarded["instance_id"],
                boarded["x"],
                boarded["y"],
                boarded["z"],
            ),
            (1461, 0, -3, -3, -8),
        )
        from wakfu_server.combat_geometry import published_geometry

        self.assertIn(neo_intro_5609.HQ_ENTRY_WALK, published_geometry(1461).edges)
        with self.store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
            self.store.lock_character(
                db, account, generation, owner["id"], selected=True
            )
            source = self.store.character(account, owner["id"], db)
            self.assertEqual(
                (source["map_id"], source["x"], source["y"], source["z"]),
                (1461, *neo_intro_5609.HQ_ENTRY_WALK[0]),
            )
            # The installed directed edge is the one-step walk onto the native
            # HQ portal approach; emulate that committed player movement.
            db.execute(
                "UPDATE characters SET x=%s,y=%s,z=%s WHERE id=%s",
                (*neo_intro_5609.HQ_ENTRY_WALK[1], owner["id"]),
            )
            source = self.store.character(account, owner["id"], db)
        from wakfu_server import generic_transports

        door = generic_transports.resolve(
            source,
            struct.pack(">qiBi", 35290, 4741, 0, 2),
            source_allowed=lambda *_: True,
        )
        hq, packets = mission_transport.transition(
            self.store,
            account,
            generation,
            source,
            door,
            native_zaap=False,
        )
        self.assertEqual((hq["map_id"], hq["x"], hq["y"], hq["z"]), (1464, 0, -6, 0))
        with self.store.connection() as db:
            progress = storage.load_locked(db, owner["id"])
            self.assertIn(11564, progress["objectives"])
            self.assertTrue(packets)
            db.execute(
                "UPDATE characters SET x=4,y=-10,z=0 WHERE id=%s", (owner["id"],)
            )
            location = self.store.character(account, owner["id"], db)

        body = struct.pack(">qHH", 35518, 0, 0)
        result = neo_intro_5609.hq_reply(
            self.store,
            account,
            generation,
            location,
            body,
            loaded=True,
            blocked=False,
        )
        self.assertTrue(result["applied"])
        self.assertIn(5609, result["completed"])
        from wakfu_server.ecology_feedback import information

        self.assertEqual(
            result["packets"][-1], information(neo_intro_5609.HQ_REPLY_TEXT)
        )
        self.assertTrue(
            all(
                isinstance(opcode, int) and isinstance(body, bytes)
                for opcode, body in result["packets"]
            )
        )
        duplicate = interactive_missions.interact(
            self.store,
            account,
            generation,
            location,
            body,
            loaded=True,
            blocked=False,
        )
        self.assertFalse(duplicate["applied"])
        with self.store.connection() as db:
            state = storage.load_locked(db, owner["id"])
            rows = db.execute(
                "SELECT reward_key,delivered_at FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=5609 ORDER BY reward_key",
                (owner["id"],),
            ).fetchall()
            self.assertEqual(state["completed"].count(5609), 1)
            self.assertEqual(
                [row["reward_key"] for row in rows], ["10422", "10483", "10484"]
            )
            self.assertTrue(all(row["delivered_at"] is not None for row in rows))
            self.assertEqual(storage.pending_rewards(db, owner["id"]), [])
            items = db.execute(
                "SELECT reference,quantity FROM inventory_items WHERE character_id=%s "
                "AND reference=32704 ORDER BY reference",
                (owner["id"],),
            ).fetchall()
            self.assertEqual(
                [(row["reference"], row["quantity"]) for row in items],
                [(32704, 1)],
            )
            quest_items = db.execute(
                "SELECT quantity FROM character_quest_items WHERE character_id=%s "
                "AND reference=32817",
                (owner["id"],),
            ).fetchone()
            self.assertIsNotNone(quest_items)
            self.assertEqual(quest_items["quantity"], 10)

        # Completed owners may use this sole HQ ingress again. It moves them
        # through the same standard travel commit but cannot replay the quest.
        with self.store.connection() as db:
            db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
            self.store.lock_character(
                db, account, generation, owner["id"], selected=True
            )
            db.execute(
                "UPDATE characters SET map_id=1135,instance_id=0,x=-16,y=44,z=-60 "
                "WHERE id=%s",
                (owner["id"],),
            )
            completed_owner = self.store.character(account, owner["id"], db)
        reentry = neo_intro_5609.ship_board_route(
            completed_owner, struct.pack(">qHH", 35493, 0, 0)
        )
        reentered, _ = mission_transport.transition(
            self.store,
            account,
            generation,
            completed_owner,
            reentry,
            native_zaap=False,
            authorize=neo_intro_5609.authorize_ship_board,
        )
        self.assertEqual(
            (reentered["map_id"], reentered["x"], reentered["y"], reentered["z"]),
            (1461, -3, -3, -8),
        )

        reselected_generation = self.store.begin_session(account)
        self.store.select_character(account, reselected_generation, owner["id"])
        with self.store.connection() as db:
            reselected = self.store.character(account, owner["id"], db)
            persisted = storage.load_locked(db, owner["id"])
            reward_status = db.execute(
                "SELECT count(*) AS total,count(*) FILTER (WHERE delivered_at IS NOT NULL) "
                "AS delivered,count(*) FILTER (WHERE delivered_at IS NULL) AS pending "
                "FROM character_achievement_reward_outbox "
                "WHERE character_id=%s AND achievement_id=5609",
                (owner["id"],),
            ).fetchone()
            self.assertEqual(
                (reselected["map_id"], reselected["x"], reselected["y"]), (1461, -3, -3)
            )
            self.assertIn(5609, persisted["completed"])
            self.assertEqual(storage.pending_rewards(db, owner["id"]), [])
            self.assertEqual(
                (
                    reward_status["total"],
                    reward_status["delivered"],
                    reward_status["pending"],
                ),
                (3, 3, 0),
            )

    def test_uncommitted_or_wrong_hq_event_cannot_settle(self):
        self.set_mode(True)
        events = (
            ({"id": 1, "map_id": 1461, "instance_id": 0}, "neo_hq_entered", 4741),
            ({"id": 1, "map_id": 1464, "instance_id": 2}, "neo_hq_entered", 4741),
            ({"id": 1, "map_id": 1464, "instance_id": 0}, "transport_entered", 4741),
            ({"id": 1, "map_id": 1464, "instance_id": 0}, "neo_hq_entered", 4740),
        )
        with self.store.connection() as db, patch(
            "wakfu_server.achievements.mission_toolkit.settle"
        ) as settle:
            for character, kind, reference in events:
                self.assertEqual(
                    neo_intro_5609.settle(
                        db,
                        self.store,
                        character,
                        token="wrong-source",
                        kind=kind,
                        reference=reference,
                    ),
                    [],
                )
            settle.assert_not_called()
