"""Native staged waves reuse terrain only behind authentic earlier victory gates."""

from contextlib import nullcontext
from copy import deepcopy
import json
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from wakfu_server.combat_geometry import prepare_geometry
from wakfu_server import owned_story_mechanics as mechanics
from wakfu_server.owned_story_encounters import compile_rooms
from wakfu_server.owned_story_configuration import validate_sequential_arenas
from wakfu_server.combat_mission_allies import admit, validate, VOYAGE_POLICY
from wakfu_server import owned_story_admission as admission

ROOT = Path(__file__).parents[1]
PROFILES = ROOT / "wakfu_server/maps/owned_story_profiles"


class OwnedStoryStageTests(unittest.TestCase):
    def setUp(self):
        self.encounters = json.loads(
            (PROFILES / "zinit-voyage-980.encounters.json").read_text()
        )
        self.controller = json.loads(
            (PROFILES / "zinit-voyage-980.controller-fragment.json").read_text()
        )
        self.native = json.loads(
            (PROFILES / "zinit-voyage-980.native-fragment.json").read_text()
        )
        self.terrain = json.loads(
            (ROOT / "tests/fixtures/native_zinit_ship_deck.json").read_text()
        )
        self.monsters = {
            row["ref"]: row
            for row in json.loads(
                (ROOT / "tests/fixtures/native_zinit_ship_monsters.json").read_text()
            )
        }

    def compile(self, document=None):
        return compile_rooms(
            document or self.encounters,
            geometry=prepare_geometry(self.terrain),
            exploration=self.terrain,
            monster=self.monsters.__getitem__,
        )

    def test_native_three_five_six_waves_reuse_only_victory_qualified_deck(self):
        rooms, topology = self.compile()
        self.assertEqual(
            [sum(row["count"] for row in room["monsters"]) for room in rooms], [3, 5, 6]
        )
        self.assertTrue(all(room["cells"] == topology[0]["cells"] for room in topology))
        validate_sequential_arenas(self.controller, topology)
        invalid = deepcopy(topology)
        invalid[1]["requires"] = ["voyage-stage-1-admission"]
        with self.assertRaisesRegex(ValueError, "earlier actual victory"):
            validate_sequential_arenas(self.controller, invalid)
        no_explicit_reuse = deepcopy(self.encounters)
        no_explicit_reuse.pop("sequential_arenas")
        with self.assertRaisesRegex(ValueError, "overlap"):
            self.compile(no_explicit_reuse)

    def test_each_phase_preserves_native_program_and_real_spawn_arguments(self):
        selected = dict(map_id=980)
        character = dict(instance_id=99)
        for room, event, scenario, refs in (
            (1, 15993, 2015, [3771, 3771, 3771]),
            (2, 16008, 2018, [3783, 3783, 3783, 3784, 3784]),
            (3, 15999, 2016, [3769, 3769, 3769, 3770, 3770, 3770]),
        ):
            members = [dict(id=-n - 1, ref=ref) for n, ref in enumerate(refs)]
            db = Mock()
            db.execute.return_value.fetchone.return_value = dict(
                members=members, status="available", asset_map_id=980
            )
            effect = dict(
                event=event,
                arguments=list(
                    self.native["argument_sources"][str(event)]["room_actors"]
                ),
            )
            with patch.object(mechanics, "sources", return_value=self.native):
                arguments = mechanics._arguments(db, character, effect, selected)
                packet, body = mechanics.scenario_packet(selected, event, arguments)
                self.assertEqual(packet, 13411)
                self.assertEqual(
                    struct.unpack(">BiiB", body[:10]),
                    (0, event, scenario, len(arguments)),
                )
                self.assertEqual(arguments, [-n - 1 for n in range(len(arguments))])
                members[0]["ref"] = 1
                with self.assertRaisesRegex(ValueError, "actual native room actor"):
                    mechanics._arguments(db, character, effect, selected)
        self.assertEqual(self.native["scenes"], {})
        self.assertIsNone(self.controller["admission"]["objective_id"])
        self.assertTrue(
            all(
                effect["kind"] != "quest_objective"
                for step in self.controller["steps"]
                for effect in step["effects"]
            )
        )

    def test_flex_provisional_footprint_stays_in_room_two_at_the_west_edge(self):
        from wakfu_server.combat_encounter_scene_helpers import prepare_scene_roster
        from wakfu_server.combat_actor_snapshot import native_actor_catalog
        from wakfu_server.combat_obstacle_condition import footprint

        config = json.loads(
            (PROFILES / "ereboria-5057-flex-lab-1383.configuration.json").read_text()
        )
        selected = admission.controller.policy(config)
        owner = dict(id=7, account_id=2, map_id=1383, instance_id=99, x=8, y=-33, z=0)
        guards = [
            dict(id=-i, ref=ref, map_id=1383, instance_id=99, x=x, y=y, z=0)
            for i, (ref, x, y) in enumerate(
                ((5397, 17, -34), (5398, 16, -34), (5398, 17, -35)), 1
            )
        ]
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [
            dict(current_room=2, status="active"),
            dict(current_room=2, status="active"),
            dict(status="available", members=guards, asset_map_id=1383),
        ]
        store = SimpleNamespace(connection=lambda: nullcontext(db))
        completed = {"lab-owner-ready", "lab-flex-stage-1-settled"}
        with (
            patch(
                "wakfu_server.dungeon_runtime.configuration_for_instance",
                return_value=({}, config),
            ),
            patch.object(
                admission.controller, "_scope", return_value=(selected, completed)
            ),
            patch("wakfu_server.owned_story_refresh.pending", return_value=None),
            patch(
                "wakfu_server.achievements.storage.load_locked",
                return_value=dict(
                    running=[5057],
                    objectives=[10514],
                ),
            ),
            patch(
                "wakfu_server.npc_actor_identity.allocate_block", return_value=100000
            ),
        ):
            stage = admission.prepare(store, owner, guards)
            members, _ = prepare_scene_roster(
                store,
                owner,
                guards,
                mission_allies=stage["mission_allies"],
                helper_cells=stage["helper_cells"],
            )
        cells = {tuple(c) for c in config["topology"]["rooms"][1]["cells"]}
        self.assertEqual(stage["helper_cells"], cells)
        self.assertNotIn((6, -34, 0), cells)
        self.assertEqual(tuple(members[:-1]), tuple(guards))
        helper = members[-1]
        self.assertEqual(helper["ref"], 5400)
        center = tuple(helper[k] for k in "xyz")
        radius = native_actor_catalog()["npc_profiles"]["5400"]["physical_radius"]
        self.assertTrue(
            {(x, y, center[2]) for x, y in footprint(center, radius)} <= cells
        )

    def test_owned_stage_admits_native_ally_only_for_exact_durable_original_group(self):
        configuration = json.loads(
            (PROFILES / "zinit-reef-980.configuration.v2.json").read_text()
        )
        selected = admission.controller.policy(configuration)
        room = configuration["topology"]["rooms"][0]
        character = dict(id=7, account_id=2, map_id=980, instance_id=99, x=0, y=-3, z=0)
        members = [
            dict(
                id=-n - 1,
                ref=placement["reference"],
                map_id=980,
                instance_id=99,
                **dict(zip("xyz", placement["cell"])),
            )
            for n, placement in enumerate(
                room["encounter_scene"]["fixed_actor_placements"]
            )
        ]
        db = Mock()

        def execute(sql, params):
            if "FROM dungeon_room_runs" in sql:
                self.assertEqual(params, (99,))
                value = dict(current_room=1, status="active")
            elif "FROM dungeon_room_spawn_receipts" in sql:
                self.assertEqual(params, (99, 1))
                value = dict(members=members, status="available", asset_map_id=980)
            else:
                self.fail(f"Unexpected stage admission query: {sql}")
            return SimpleNamespace(fetchone=lambda: value)

        db.execute.side_effect = execute
        store = SimpleNamespace(connection=lambda: nullcontext(db))
        with patch(
            "wakfu_server.dungeon_runtime.configuration_for_instance",
            return_value=({}, configuration),
        ), patch.object(
            admission.controller, "_scope", return_value=(selected, set())
        ), patch(
            "wakfu_server.owned_story_refresh.pending", return_value=None
        ), patch.object(
            mechanics, "sources", return_value=self.native
        ), patch.object(
            mechanics, "executor", return_value=Mock()
        ), patch.object(
            admission.controller,
            "_settle",
            return_value=dict(packets=[(13411, b"native")]),
        ) as settle:
            result = admission.prepare(store, character, members)
            self.assertEqual(result["packets"], [(13411, b"native")])
            self.assertEqual(
                validate(result["mission_allies"], character, members)["helpers"],
                (("sailor", 3781, 15, "player", "self"),),
            )
            self.assertEqual(settle.call_args.kwargs["kind"], "room_admission")
            self.assertEqual(settle.call_args.kwargs["reference"], 1)
            displaced = deepcopy(members)
            displaced[0]["x"] += 1
            with self.assertRaisesRegex(ValueError, "durable live group"):
                admission.prepare(store, character, displaced)
            settle.assert_called_once()
        wrong = deepcopy(members)
        wrong[0]["ref"] = 3783
        with self.assertRaises(ValueError):
            admit(character, wrong, policy=VOYAGE_POLICY, room=1)

    def test_available_observer_uses_the_durable_group_without_constructing_an_ally(
        self,
    ):
        character = dict(id=7, account_id=2, map_id=980, instance_id=99, x=0, y=-3, z=0)
        members = [dict(id=-1, ref=3771, map_id=980, instance_id=99, x=1, y=-3, z=0)]
        selected = dict(
            map_id=980, steps=[dict(kind="room_available", reference=1, requires=[])]
        )
        db = Mock()

        def execute(sql, *args):
            value = (
                dict(current_room=1, status="active")
                if "dungeon_room_runs" in sql
                else dict(members=members, status="available", asset_map_id=980)
            )
            return SimpleNamespace(fetchone=lambda: value)

        db.execute.side_effect = execute
        store = SimpleNamespace(connection=lambda: nullcontext(db))
        with patch(
            "wakfu_server.dungeon_runtime.configuration_for_instance",
            return_value=({}, {}),
        ), patch.object(
            admission.controller, "policy", return_value=selected
        ), patch.object(
            admission.controller, "_scope", return_value=(selected, set())
        ), patch(
            "wakfu_server.owned_story_refresh.pending", return_value=None
        ), patch.object(
            mechanics, "sources", return_value=self.native
        ), patch.object(
            mechanics, "executor", return_value=Mock()
        ), patch.object(
            admission.controller,
            "_settle",
            return_value=dict(packets=[(13411, b"intro")]),
        ) as settle, patch(
            "wakfu_server.combat_mission_allies.admit"
        ) as ally:
            self.assertEqual(
                admission.observe_room_available(store, character), [(13411, b"intro")]
            )
            self.assertEqual(settle.call_args.kwargs["kind"], "room_available")
            ally.assert_not_called()
