"""Focused normal-attack autostart from pinned owned story room groups."""

import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from wakfu_server import owned_story_auto_start, owned_story_controller

PROFILE = (
    Path(__file__).parents[1]
    / "wakfu_server/maps/owned_story_profiles/huppermage-platform-1030.configuration.json"
)


class Cursor:
    def __init__(self, row=None, rows=None):
        self._row, self._rows = row, list(rows or [])

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class OwnedStoryAutoStartTests(unittest.TestCase):
    def setUp(self):
        self.configuration = json.loads(PROFILE.read_text())
        self.selected = owned_story_controller.policy(self.configuration)
        self.character = dict(
            id=81,
            account_id=19,
            map_id=1030,
            instance_id=501,
            x=128,
            y=-15,
            z=0,
        )
        placements = self.configuration["topology"]["rooms"][0]["encounter_scene"][
            "fixed_actor_placements"
        ]
        self.group_members = [
            dict(
                id=-99001 - index,
                ref=placement["reference"],
                x=placement["cell"][0],
                y=placement["cell"][1],
                z=placement["cell"][2],
                map_id=1030,
                instance_id=501,
            )
            for index, placement in enumerate(placements)
        ]
        self.group = dict(
            group_id=701, members=[dict(row) for row in self.group_members]
        )
        self.durable_group = dict(
            group_id=701,
            asset_map_id=1030,
            members=[dict(row) for row in self.group_members],
            status="available",
        )
        self.members = [dict(character_id=81)]
        self.story_receipt = dict(
            schema=owned_story_controller.SCHEMA,
            profile_sha256=owned_story_controller._digest(self.selected),
            owner=81,
            instance_id=501,
            step="platform-ready",
        )
        self.previous_encounter = None
        self.db = self.Database(self)
        self.store = self.Store(self.db, self.character)
        self.state = SimpleNamespace(
            loaded=True,
            service="world",
            character=dict(self.character),
            fight=None,
            combat_session=None,
            spectator_session=None,
            pending_guardian_attack=None,
            connection=SimpleNamespace(owned_story_auto_frontier=None),
            account_id=19,
            generation="generation-1",
        )
        self.notices = []
        self.session = SimpleNamespace(
            state=self.state,
            runtime=SimpleNamespace(
                STORE=self.store,
                send=lambda *args: self.notices.append(args),
                wire=SimpleNamespace(chat=lambda row, text: text),
            ),
        )

    class Database:
        def __init__(self, case):
            self.case = case
            self.calls = []

        def execute(self, query, params=None):
            self.calls.append((query, params))
            if "SELECT i.context_route_key" in query:
                return Cursor(
                    dict(
                        context_route_key=self.case.configuration["route"]["key"],
                        context_policy_version=self.case.configuration["version"],
                        start_map_id=self.case.configuration["topology"][
                            "asset_map_id"
                        ],
                    )
                )
            if "SELECT character_id FROM dungeon_instance_members" in query:
                return Cursor(rows=self.case.members)
            if "SELECT map_id,instance_id,x,y,z FROM characters" in query:
                return Cursor(
                    {
                        key: self.case.character[key]
                        for key in ("map_id", "instance_id", "x", "y", "z")
                    }
                )
            if "SELECT event_key,payload FROM character_achievement_events" in query:
                receipt = self.case.story_receipt
                return Cursor(
                    rows=[
                        dict(
                            event_key=owned_story_controller._key(
                                self.case.selected, 501, receipt["step"]
                            ),
                            payload=receipt,
                        )
                    ]
                )
            if "SELECT r.group_id,r.asset_map_id,g.members,g.status" in query:
                return Cursor(dict(self.case.durable_group))
            if "SELECT status FROM dungeon_room_encounters" in query:
                if "encounter_scope='main'" not in query or params != (
                    self.case.character["instance_id"],
                    self.case.durable_group.get("room_order", 1),
                ):
                    raise AssertionError((query, params))
                return Cursor(self.case.previous_encounter)
            if "SELECT context_policy_version FROM dungeon_instances" in query:
                return Cursor(
                    {"context_policy_version": self.case.configuration["version"]}
                )
            raise AssertionError(f"Unexpected SQL in focused autostart test: {query}")

    class Store:
        def __init__(self, db, character):
            self.db, self.character_row = db, character

        def connection(self):
            return self

        def __enter__(self):
            return self.db

        def __exit__(self, *_args):
            return False

        def character(self, account_id, character_id, _db):
            if (account_id, character_id) != (19, 81):
                return None
            return dict(self.character_row)

    def call_queue(self, **kwargs):
        with patch(
            "wakfu_server.dungeon_runtime_config.pinned_configuration",
            return_value=self.configuration,
        ):
            return owned_story_auto_start.queue(
                self.session, self.group, configuration=self.configuration, **kwargs
            )

    def test_throne_challenge_needs_arrival_and_entry_into_the_room(self):
        path = PROFILE.with_name("osamosa-throne-challenge-1287.configuration.json")
        self.configuration = json.loads(path.read_text())
        self.selected = owned_story_controller.policy(self.configuration)
        actor = dict(id=-99001, ref=5214, map_id=1287, instance_id=501, x=0, y=-13, z=0)
        self.group = dict(group_id=701, members=[actor])
        self.durable_group.update(asset_map_id=1287, room_order=1, members=[actor])
        self.character.update(map_id=1287, x=0, y=0, z=0)
        self.state.character.update(self.character)
        self.story_receipt.update(
            step="throne-arrived",
            profile_sha256=owned_story_controller._digest(self.selected),
        )
        self.assertFalse(self.call_queue())
        self.character["y"] = self.state.character["y"] = -5
        with patch.object(
            owned_story_controller, "_scope", return_value=(self.selected, set())
        ):
            self.assertFalse(self.call_queue())
        self.assertTrue(self.call_queue())
        self.assertEqual(
            self.state.pending_guardian_attack,
            struct.pack(">qiihB", actor["id"], 0, -13, 0, 0),
        )
        self.assertEqual(
            self.state.owned_story_ambush_admission["ready_steps"], ("throne-arrived",)
        )
        self.assertFalse(self.call_queue())

    def test_pandora_corridor_waits_for_security_trigger_and_live_room(self):
        path = PROFILE.with_name("pandora-security-corridor-841.configuration.json")
        self.configuration = json.loads(path.read_text())
        self.selected = owned_story_controller.policy(self.configuration)
        self.assertNotIn("automatic_room_start", self.selected)
        (victory,) = (
            step for step in self.selected["steps"] if step["kind"] == "room_victory"
        )
        rule = dict(
            room_order=1, requires=["security-armed"], evidence=victory["evidence"]
        )
        self.assertEqual(
            owned_story_auto_start.declaration(self.selected),
            dict(schema="owned-room-auto-start-v2", rooms=[rule]),
        )
        self.assertIsNone(owned_story_auto_start.requirements(self.selected, 2))
        changed = dict(self.selected, provenance="Unreviewed controller")
        self.assertIsNone(owned_story_auto_start.declaration(changed))

        (room,) = self.configuration["topology"]["rooms"]
        self.character.update(map_id=841, x=0, y=-10, z=0)
        self.state.character.update(self.character)
        monsters = self.configuration["compiled_plan"]["rooms"][0]["monsters"]
        actors = [
            dict(
                id=-99001 - index,
                ref=monster["ref_id"],
                map_id=841,
                instance_id=501,
                **dict(zip("xyz", room["cells"][index])),
            )
            for index, monster in enumerate(monsters)
        ]
        self.group = dict(group_id=701, members=tuple(actors))
        self.durable_group = dict(
            group_id=701,
            asset_map_id=841,
            room_order=1,
            members=actors,
            status="available",
        )
        execute = self.db.execute

        def before_trigger(query, params=None):
            if "FROM character_achievement_events" in query:
                return Cursor(rows=[])
            return execute(query, params)

        with patch.object(self.db, "execute", side_effect=before_trigger):
            self.assertFalse(self.call_queue())
        self.story_receipt.update(
            step="security-armed",
            profile_sha256=owned_story_controller._digest(self.selected),
        )
        self.durable_group["room_order"] = 2
        self.assertFalse(self.call_queue())
        self.durable_group["room_order"] = 1
        self.character["z"] = self.state.character["z"] = 1
        self.assertFalse(self.call_queue())
        self.assertIsNone(self.state.pending_guardian_attack)
        self.character["z"] = self.state.character["z"] = 0
        self.assertTrue(self.call_queue())
        self.assertEqual(
            self.state.pending_guardian_attack,
            struct.pack(">qiihB", actors[0]["id"], *room["cells"][0], 0),
        )
        ticket = self.state.owned_story_ambush_admission
        self.assertEqual(ticket["ready_steps"], ("security-armed",))
        self.assertEqual(ticket["room_order"], 1)
        self.assertFalse(self.call_queue())

    def test_pandora_trophy_defense_stays_manual_after_energy_check(self):
        path = PROFILE.with_name("pandora-trophy-defense-842.configuration.json")
        self.configuration = json.loads(path.read_text())
        selected = owned_story_controller.policy(self.configuration)
        self.assertIsNone(owned_story_auto_start.declaration(selected))
        self.assertIsNone(owned_story_auto_start.requirements(selected, 1))
        self.state.character.update(map_id=842, x=0, y=-13, z=14)
        completed = {"trophy-arrived", "energy-checked"}
        with patch.object(
            owned_story_controller, "_scope", return_value=(selected, completed)
        ):
            self.assertFalse(self.call_queue())
        self.assertIsNone(self.state.pending_guardian_attack)
        self.assertFalse(self.db.calls)  # No lookup of an automatic spawn.

    def test_pinned_voyage_only_queues_the_three_victory_gated_deck_rooms(self):
        path = PROFILE.with_name("zinit-reef-980.configuration.v2.json")
        self.configuration = json.loads(path.read_text())
        selected = owned_story_controller.policy(self.configuration)
        digest = "182ceb4b09fb99a01fb74ae18d62d2277dd4cfcbb7c37819928d28ea9a4722c3"
        self.assertNotIn("automatic_room_start", selected)
        policy = owned_story_auto_start.declaration(selected)
        self.assertEqual(policy["schema"], "owned-room-auto-start-v2")
        self.assertEqual(
            [(row["room_order"], row["requires"]) for row in policy["rooms"]],
            [(1, []), (2, ["voyage-stage-1-victory"]), (3, ["voyage-stage-2-victory"])],
        )
        for order in (4, 5, 6):
            self.assertIsNone(owned_story_auto_start.requirements(selected, order))
        # Preserve existing pinned receipts. A different controller with the same
        # id cannot inherit this exception or request an empty prerequisite list.
        self.assertEqual(owned_story_controller._digest(selected), digest)
        changed = dict(selected, provenance="Modified voyage")
        self.assertIsNone(owned_story_auto_start.declaration(changed))
        with self.assertRaises(ValueError):
            owned_story_auto_start.declaration(
                dict(changed, automatic_room_start=policy)
            )

    def test_voyage_deck_needs_live_spawn_owner_pose_and_previous_victory(self):
        path = PROFILE.with_name("zinit-reef-980.configuration.v2.json")
        self.configuration = json.loads(path.read_text())
        self.selected = owned_story_controller.policy(self.configuration)
        completed = set()
        self.state.character.update(map_id=980, x=1, y=-2, z=0)
        with patch.object(
            owned_story_controller, "_scope", return_value=(self.selected, completed)
        ):
            for room in self.configuration["topology"]["rooms"][:3]:
                order = room["order"]
                placements = room["encounter_scene"]["fixed_actor_placements"]
                members = [
                    dict(
                        id=-98001 - index,
                        ref=actor["reference"],
                        map_id=980,
                        instance_id=501,
                        **dict(zip("xyz", actor["cell"])),
                    )
                    for index, actor in enumerate(placements)
                ]
                self.group = dict(group_id=700 + order, members=tuple(members))
                self.durable_group.update(
                    room_order=order,
                    group_id=700 + order,
                    asset_map_id=980,
                    members=members,
                    status="available",
                )
                if order > 1:
                    completed.add(f"voyage-stage-{order - 1}-admission")
                    self.assertFalse(self.call_queue())
                    completed.add(f"voyage-stage-{order - 1}-victory")
                self.durable_group["status"] = "fighting"
                self.assertFalse(self.call_queue())
                self.durable_group["status"] = "available"
                self.state.character["z"] = -6
                self.assertFalse(self.call_queue())
                self.state.character["z"] = 0
                self.assertTrue(self.call_queue())
                self.assertEqual(
                    self.state.pending_guardian_attack,
                    struct.pack(">qiihB", members[0]["id"], *placements[0]["cell"], 0),
                )
                self.assertEqual(
                    self.state.owned_story_ambush_admission["room_order"], order
                )
                self.assertFalse(self.call_queue())
                self.state.pending_guardian_attack = None
                self.state.selected_group = dict(key=(980, 501, 700 + order))
                owned_story_auto_start.rejected_placement(self.state)
                self.assertFalse(self.call_queue())
                self.assertFalse(self.call_queue())
                self.state.character["x"] = 0
                self.assertFalse(
                    self.call_queue()
                )  # This cell is outside the deck arena.
                self.state.character["y"] = -3
                self.assertTrue(self.call_queue())
                self.state.pending_guardian_attack = None
                self.state.character.update(x=1, y=-2)
                for result in ("defeat", "aborted"):
                    self.previous_encounter = dict(status=result)
                    self.notices.clear()
                    self.assertFalse(self.call_queue())
                    self.assertFalse(self.call_queue())
                    self.state.character.update(x=0, y=-3)
                    self.assertFalse(self.call_queue())
                    self.assertEqual(len(self.notices), 1)
                    self.assertEqual(
                        owned_story_auto_start.deck_retry_position(
                            self.state.connection, self.state.character
                        ),
                        (980, 0, -3, 0),
                    )
                    self.state.character.update(x=1, y=-2)
                    self.assertTrue(self.call_queue())
                    self.assertIsNone(self.state.connection.owned_story_deck_retry)
                    self.state.pending_guardian_attack = None
                self.previous_encounter = None

    def test_non_deck_retry_waits_for_fresh_approach_after_return_and_reconnect(self):
        # The platform owner can return at 5 HP already next to the first enemy.
        self.character.update(x=125, hp=5)

        def walk_to(x):
            self.character["x"] = self.state.character["x"] = x
            return self.call_queue()

        for result in ("defeat", "aborted"):
            with self.subTest(result=result):
                self.previous_encounter = dict(status=result)
                self.notices.clear()
                for generation in ("return", "reconnect"):
                    self.state.connection = SimpleNamespace(
                        owned_story_auto_frontier=None
                    )
                    self.state.generation = generation
                    self.state.character = dict(self.character)
                    self.state.pending_guardian_attack = None
                    self.state.owned_story_ambush_admission = None
                    self.assertFalse(self.call_queue())
                    self.assertFalse(self.call_queue())  # Idle on the adjacent tile.
                    self.assertIsNone(self.state.pending_guardian_attack)
                    self.assertIsNone(self.state.owned_story_ambush_admission)
                self.assertEqual([notice[2] for notice in self.notices], [674, 674])

                self.assertFalse(walk_to(126))  # Walking away must stay safe.
                self.durable_group["status"] = "fighting"
                self.assertFalse(walk_to(125))
                self.durable_group["status"] = "available"
                self.assertFalse(walk_to(126))
                self.assertTrue(walk_to(125))
                self.assertEqual(
                    self.state.pending_guardian_attack,
                    struct.pack(">qiihB", -99001, 124, -15, 0, 0),
                )
                self.assertEqual(
                    self.state.owned_story_ambush_admission["generation"], "reconnect"
                )
                self.assertIsNone(self.state.connection.owned_story_deck_retry)
                self.assertFalse(self.call_queue())

    def test_dj_retry_waits_for_accepted_speaker_after_a_prior_attempt(self):
        path = PROFILE.with_name("bilbyza-raft-557.dj-candidate.configuration.json")
        self.configuration = json.loads(path.read_text())
        self.selected = owned_story_controller.policy(self.configuration)
        self.character.update(map_id=557, x=-20, y=-17, z=3)
        self.state.character.update(self.character)
        self.group["members"] = [
            dict(id=-99001, ref=2502, x=-21, y=-17, z=3, map_id=557, instance_id=501)
        ]
        self.durable_group.update(
            asset_map_id=557, members=self.group["members"], room_order=1
        )
        self.story_receipt.update(
            step="dj-requested",
            profile_sha256=owned_story_controller._digest(self.selected),
        )

        self.assertTrue(self.call_queue())  # Recover an accepted first request.
        self.state.pending_guardian_attack = None
        for outcome in ("defeat", "aborted"):
            self.previous_encounter = {"status": outcome}
            self.assertFalse(
                self.call_queue()
            )  # An ordinary load or poll leaves the exit free.
            self.assertFalse(self.call_queue(npc_reference=2470))
            self.assertIsNone(self.state.pending_guardian_attack)

        self.assertTrue(self.call_queue(npc_reference=2502))
        self.assertEqual(
            self.state.pending_guardian_attack,
            struct.pack(">qiihB", -99001, -21, -17, 3, 0),
        )

    def test_dj_speaker_projects_for_running_quest_after_failed_attempt_only(self):
        from wakfu_server import owned_story_npcs

        profile_path = PROFILE.parent.parent / (
            "owned_story_npc_profiles/bilbyza-raft-557.dj-candidate.json"
        )
        profile = json.loads(profile_path.read_text())
        self.configuration = {"version": profile["policy_version"]}
        self.character.update(
            map_id=557, instance_id=(1 << 57) + 501, x=-20, y=-17, z=3
        )
        completed = {"raft-loaded"}
        progress = {"running": [1264], "completed": [1263], "objectives": []}
        with (
            patch.object(owned_story_npcs, "profiles", return_value=(profile,)),
            patch.object(
                owned_story_controller, "recognizes_instance", return_value=True
            ),
            patch.object(
                owned_story_controller,
                "_scope",
                return_value=({"id": profile["controller_id"]}, completed),
            ),
            patch.object(
                owned_story_npcs.owned_story_refresh, "pending", return_value=None
            ),
            patch.object(
                owned_story_npcs.storage, "load_locked", return_value=progress
            ),
        ):

            def visible():
                return [
                    row["reference_id"]
                    for row in owned_story_npcs.rows(
                        self.db, self.store, self.character, rendering=True
                    )
                ]

            self.assertEqual(visible(), [2502])
            completed.add("dj-requested")
            self.assertEqual(
                visible(), []
            )  # The first accepted action is still being admitted.
            for outcome in ("active", "defeat", "aborted", "victory"):
                self.previous_encounter = {"status": outcome}
                self.assertEqual(
                    visible(), [2502] if outcome in ("defeat", "aborted") else []
                )
            self.previous_encounter = {"status": "defeat"}
            progress.update(running=[], completed=[1263, 1264])
            self.assertEqual(visible(), [])

    def test_loaded_sole_owner_queues_only_the_durable_native_group(self):
        # Runtime group providers return an ordered tuple while PostgreSQL's
        # JSON group membership is decoded as a list.
        self.group["members"] = tuple(dict(row) for row in self.group_members)
        self.assertTrue(self.call_queue())
        self.assertEqual(
            self.state.pending_guardian_attack,
            struct.pack(">qiihB", -99001, 124, -15, 0, 0),
        )
        self.assertEqual(len(self.db.calls), 5)
        self.assertTrue(
            owned_story_auto_start.queue(
                self.session, self.group, configuration=self.configuration
            )
            is False
        )
        self.assertEqual(len(self.db.calls), 5)  # Duplicate pending queue is inert.

        self.state.pending_guardian_attack = None
        changed = [dict(row) for row in self.group_members]
        changed[1]["id"] -= 1
        self.group["members"] = tuple(changed)
        with self.assertRaisesRegex(
            ValueError, "differs from its durable native group"
        ):
            self.call_queue()
        self.assertIsNone(self.state.pending_guardian_attack)
        self.assertEqual(len(self.db.calls), 10)

    def test_wild_estate_room_two_waits_for_actual_pose_then_queues_native_group(self):
        path = Path(__file__).parents[1] / (
            "wakfu_server/maps/owned_story_profiles/"
            "wild-estate-excavation-713.configuration.json"
        )
        self.configuration = json.loads(path.read_text())
        self.selected = owned_story_controller.policy(self.configuration)
        self.character.update(map_id=713, x=3, y=0, z=0)
        self.state.character.update(map_id=713, x=3, y=0, z=0)
        self.group_members = [
            dict(
                id=-71302 - index,
                ref=2765,
                x=12,
                y=8 + index,
                z=0,
                map_id=713,
                instance_id=501,
            )
            for index in range(2)
        ]
        self.group = dict(
            group_id=702, members=[dict(row) for row in self.group_members]
        )
        self.durable_group = dict(
            group_id=702,
            asset_map_id=713,
            members=[dict(row) for row in self.group_members],
            status="available",
            room_order=2,
        )
        self.story_receipt = dict(
            schema=owned_story_controller.SCHEMA,
            profile_sha256=owned_story_controller._digest(self.selected),
            owner=81,
            instance_id=501,
            step="excavation-first-victory",
        )

        before_room = dict(self.character)
        before_orders = owned_story_auto_start.ready_room_orders(
            self.configuration, before_room
        )
        before_frontier = (501, ("excavation-first-victory",), before_orders)
        self.assertEqual(before_orders, (1,))
        self.assertFalse(self.call_queue())
        self.assertIsNone(self.state.pending_guardian_attack)

        self.character.update(x=12, y=6, z=0)
        self.state.character.update(x=12, y=6, z=0)
        actual_orders = owned_story_auto_start.ready_room_orders(
            self.configuration, self.character
        )
        after_frontier = (501, ("excavation-first-victory",), actual_orders)
        self.assertEqual(actual_orders, (2,))
        self.assertNotEqual(before_frontier, after_frontier)
        self.assertEqual(
            owned_story_auto_start.ready_room_orders(
                self.configuration, dict(self.character, map_id=714)
            ),
            (),
        )
        self.assertTrue(self.call_queue())
        self.assertEqual(
            self.state.pending_guardian_attack,
            struct.pack(">qiihB", -71302, 12, 8, 0, 0),
        )

    def test_well_room_two_retries_until_the_qualified_story_defeat(self):
        path = PROFILE.with_name("zinit-ogrest-well-1147.configuration.json")
        self.configuration = json.loads(path.read_text())
        self.selected = owned_story_controller.policy(self.configuration)
        room = next(
            row for row in self.configuration["topology"]["rooms"] if row["order"] == 2
        )
        (boss,) = room["encounter_scene"]["fixed_actor_placements"]
        self.assertEqual(boss["reference"], 1723)
        self.character.update(map_id=1147, **dict(zip(("x", "y", "z"), room["anchor"])))
        self.state.character.update(self.character)
        self.group_members = [
            dict(
                id=-114702,
                ref=boss["reference"],
                map_id=1147,
                instance_id=501,
                **dict(zip(("x", "y", "z"), boss["cell"])),
            )
        ]
        self.group = dict(group_id=702, members=tuple(self.group_members))
        self.durable_group = dict(
            group_id=702,
            asset_map_id=1147,
            room_order=2,
            members=self.group_members,
            status="available",
        )
        rule = owned_story_auto_start.requirements(self.selected, 2)
        completed = {
            "well-opened",
            "preliminary-admitted",
            "preliminary-victory",
            "dragon-introduction",
        }
        with patch.object(
            owned_story_controller, "_scope", return_value=(self.selected, completed)
        ):
            self.assertFalse(
                owned_story_auto_start.room_ready(self.selected, rule, completed)
            )
            self.assertFalse(self.call_queue())

            completed.add("dragon-admitted")
            self.previous_encounter = {"status": "defeat"}
            self.assertTrue(
                owned_story_auto_start.room_ready(self.selected, rule, completed)
            )
            self.assertFalse(self.call_queue())  # Rest after the previous defeat.
            self.character["y"] = self.state.character["y"] = -32
            self.assertTrue(self.call_queue())
            self.assertEqual(
                self.state.pending_guardian_attack,
                struct.pack(">qiihB", -114702, *boss["cell"], 0),
            )
            self.state.pending_guardian_attack = None

            for step in ("dragon-native-defeat", "well-return-ready"):
                with self.subTest(step=step):
                    completed.add(step)
                    self.assertFalse(
                        owned_story_auto_start.room_ready(
                            self.selected, rule, completed
                        )
                    )
                    self.assertFalse(self.call_queue())
                    self.assertIsNone(self.state.pending_guardian_attack)

    def test_temple_corridor_queues_boulder_only_after_readiness_at_owner_pose(self):
        path = Path(__file__).parents[1] / (
            "wakfu_server/maps/owned_story_profiles/wild-temple-718.configuration.json"
        )
        self.configuration = json.loads(path.read_text())
        self.assertEqual(self.configuration["version"], 2)
        self.selected = owned_story_controller.policy(self.configuration)
        room = next(
            row for row in self.configuration["topology"]["rooms"] if row["order"] == 8
        )
        self.assertEqual(
            owned_story_auto_start.requirements(self.selected, 8)["requires"],
            ["corridor-started"],
        )
        (placement,) = room["encounter_scene"]["fixed_actor_placements"]
        self.assertEqual(placement["reference"], 2806)
        self.assertEqual(placement["cell"], [8, 60, -36])
        self.character.update(map_id=718, x=12, y=60, z=-36)
        self.state.character.update(self.character)
        self.group_members = [
            dict(
                id=-71808,
                ref=placement["reference"],
                map_id=718,
                instance_id=501,
                **dict(zip(("x", "y", "z"), placement["cell"])),
            )
        ]
        self.group = dict(group_id=708, members=tuple(self.group_members))
        self.durable_group = dict(
            group_id=708,
            asset_map_id=718,
            room_order=8,
            members=self.group_members,
            status="available",
        )
        self.story_receipt = dict(
            schema=owned_story_controller.SCHEMA,
            profile_sha256=owned_story_controller._digest(self.selected),
            owner=81,
            instance_id=501,
            step="artifact-taken",
        )
        original_execute = self.db.execute

        def execute(query, params=None):
            if "SELECT event_key,payload FROM character_achievement_events" in query:
                return Cursor(
                    rows=[
                        dict(
                            event_key=(
                                "owned-story:wild-temple-718:501:"
                                + self.story_receipt["step"]
                            ),
                            payload=self.story_receipt,
                        )
                    ]
                )
            return original_execute(query, params)

        with patch.object(self.db, "execute", side_effect=execute):
            # The artifact alone cannot start the chase before physical20702.
            self.assertFalse(self.call_queue())
            self.assertIsNone(self.state.pending_guardian_attack)
            self.story_receipt["step"] = "corridor-started"
            self.character.update(x=12, y=58)
            self.state.character.update(self.character)
            self.assertFalse(self.call_queue())
            self.assertIsNone(self.state.pending_guardian_attack)
            self.character.update(x=12, y=60)
            self.state.character.update(self.character)
            self.assertTrue(self.call_queue())

        self.assertEqual(
            self.state.pending_guardian_attack,
            struct.pack(">qiihB", -71808, 8, 60, -36, 0),
        )
        ticket = self.state.owned_story_ambush_admission
        self.assertEqual(ticket["room_order"], 8)
        self.assertEqual(ticket["ready_steps"], ("corridor-started",))
        self.assertEqual(
            ticket["pose"],
            dict(
                map_id=718,
                instance_id=501,
                x=12,
                y=60,
                z=-36,
            ),
        )
        self.assertEqual(self.state.character["x"] - placement["cell"][0], 4)

    def test_loading_multiowner_fighting_or_stale_group_never_queues(self):
        self.state.loaded = False
        self.assertFalse(self.call_queue())
        self.assertEqual(self.db.calls, [])
        self.state.loaded = True
        self.members.append(dict(character_id=82))
        with self.assertRaisesRegex(ValueError, "one original owner"):
            self.call_queue()
        self.members = [dict(character_id=81)]
        self.state.fight = object()
        self.assertFalse(self.call_queue())
        self.state.fight = None
        self.durable_group["asset_map_id"] = 1017
        with self.assertRaisesRegex(ValueError, "durable native group"):
            self.call_queue()
        self.assertIsNone(self.state.pending_guardian_attack)


if __name__ == "__main__":
    unittest.main()
