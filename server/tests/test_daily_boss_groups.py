from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from wakfu_server.objectives import environmental_daily_boss_groups as groups


class DailyBossGroupsTests(TestCase):
    def setUp(self):
        self.refs = [5445, 5446, 5447, 5448]
        self.rooms = [
            dict(
                order=1,
                monsters=[dict(ref_id=ref, count=1, role="boss") for ref in self.refs],
            ),
        ]
        self.authority = dict(
            category_id=691,
            minimum_level=51,
            minimum_level_authority=groups.MINIMUM_AUTHORITY,
            reward_policy=groups.REWARD_POLICY,
            native_reward_order=[9939, 9940],
            boss_references=self.refs,
            dungeon_definition_id=189,
            route_key="native_dungeon_189",
            route_policy_version=4,
            final_room_order=1,
            native_catalog_revision="revision",
            monsters_path="monsters.json",
            monsters_sha256="monsters_sha",
            plan_sha256="plan_sha",
        )
        self.config = dict(
            compiled_plan=dict(definition_id=189, document_sha256="hash"),
            evidence_hashes=dict(plan="plan_sha"),
        )
        self.contract = dict(
            definition_id=5272, version=1, minimum_level=51, required_distinct=4
        )
        self.targets = [dict(boss_reference=ref) for ref in self.refs]
        self.rewards = [
            dict(reward_id=9939, native_type=5),
            dict(reward_id=9940, native_type=6),
        ]
        self.db = SimpleNamespace(
            execute=Mock(return_value=SimpleNamespace(fetchone=lambda: self.authority))
        )
        self.run = dict(
            definition_id=189,
            context_route_key="native_dungeon_189",
            context_policy_version=4,
            catalog_hash="hash",
            room_order=1,
            rooms=self.rooms,
        )
        self.event = dict(
            fight_id=71,
            completed_dungeon_id=189,
            original_monsters=list(enumerate(self.refs, 1)),
        )

    def load(self, *, rooms=None, attest=None):
        attest = Mock() if attest is None else attest
        with (
            patch.object(groups, "pinned_configuration", return_value=self.config),
            patch.object(
                groups.dungeon_entry_paths,
                "frozen_rooms",
                return_value=self.rooms if rooms is None else rooms,
            ),
        ):
            return groups.load(
                self.db, self.contract, self.targets, self.rewards, attest=attest
            )

    def test_original_group_attests_every_native_boss_at_its_exact_index(self):
        attest = Mock()
        authority = self.load(attest=attest)
        self.assertEqual(authority["frozen_rooms"], self.rooms)
        self.assertEqual([c.args[3] for c in attest.call_args_list], self.refs)
        self.assertEqual(
            [c.kwargs for c in attest.call_args_list],
            [
                dict(native_property_id=43, target_occurrences=((i, "boss", 1),))
                for i in range(4)
            ],
        )
        with self.assertRaisesRegex(ValueError, "Native property changed"):
            self.load(attest=Mock(side_effect=ValueError("Native property changed")))

    def test_mismatched_immutable_formation_fails_closed(self):
        for field, value in (("role", "monster"), ("count", 2), ("ref_id", 5481)):
            rooms = deepcopy(self.rooms)
            rooms[0]["monsters"][-1][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(
                ValueError, "final formation"
            ):
                self.load(rooms=rooms)

    def test_only_exact_same_final_victory_earns_the_whole_group(self):
        authority = self.load()
        win = groups.winning_targets
        self.assertEqual(win(71, self.event, authority, self.run), set(self.refs))
        half = self.event["original_monsters"][:2]
        for event in (
            self.event | {"original_monsters": half},
            self.event | {"original_monsters": self.event["original_monsters"][2:]},
            self.event
            | {"original_monsters": self.event["original_monsters"][:3] + [(4, 5481)]},
            self.event
            | {"original_monsters": self.event["original_monsters"] + [(5, 5445)]},
            self.event | {"fight_id": 72},
            self.event | {"completed_dungeon_id": None},
        ):
            with self.subTest(event=event):
                self.assertEqual(win(71, event, authority, self.run), set())
        changed = deepcopy(self.rooms)
        changed[0]["monsters"].reverse()
        for patch_values in (
            dict(room_order=2),
            dict(context_route_key="foreign"),
            dict(context_policy_version=5),
            dict(catalog_hash="other"),
            dict(rooms=changed),
        ):
            with self.subTest(run=patch_values):
                self.assertEqual(
                    win(71, self.event, authority, self.run | patch_values), set()
                )

    def use_nox_henchmen(self):
        self.refs = [5715, 5716, 5717]
        self.targets = [dict(boss_reference=ref) for ref in self.refs]
        self.rewards = [
            dict(reward_id=10089, native_type=5),
            dict(reward_id=10090, native_type=6),
        ]
        self.contract.update(
            definition_id=5400,
            objective_id=11110,
            minimum_level=231,
            required_distinct=3,
            interpretation_policy=groups.HENCHMEN_POLICY,
        )
        self.authority.update(
            category_id=904,
            minimum_level=231,
            henchman_family_id=1150,
            dungeon_definition_id=202,
            route_key="native_dungeon_202",
            route_policy_version=1,
            boss_references=self.refs,
            native_reward_order=[10089, 10090],
        )
        self.config["compiled_plan"]["definition_id"] = 202
        self.config["route"] = dict(
            entry_map_id=1430,
            entry_object_id=35049,
            destination_id=4714,
            start_map_id=1429,
        )
        self.rooms[0]["monsters"] = [
            dict(ref_id=5715, role="monster", count=2),
            dict(ref_id=5716, role="monster", count=2),
            dict(ref_id=5717, role="monster", count=3),
            dict(ref_id=5718, role="boss", count=1),
        ]
        self.event.update(
            completed_dungeon_id=202,
            original_monsters=list(
                enumerate([5715, 5715, 5716, 5716, 5717, 5717, 5717, 5718], 1)
            ),
        )
        self.run.update(
            definition_id=202,
            context_route_key="native_dungeon_202",
            context_policy_version=1,
            branch_key=None,
        )

    def test_named_henchmen_attest_three_ordinary_native_breeds_and_separate_boss(self):
        self.use_nox_henchmen()
        attest = Mock()
        self.load(attest=attest)
        self.assertIn(
            "recurring_hunter_daily_nox_henchmen_authority",
            self.db.execute.call_args.args[0],
        )
        self.assertEqual(
            [c.args[3] for c in attest.call_args_list], [5715, 5716, 5717, 5718]
        )
        self.assertEqual(
            [c.kwargs for c in attest.call_args_list],
            [
                dict(native_family_id=1150, target_occurrences=((0, "monster", 2),)),
                dict(native_family_id=1150, target_occurrences=((1, "monster", 2),)),
                dict(native_family_id=1150, target_occurrences=((2, "monster", 3),)),
                dict(native_property_id=43, target_occurrences=((3, "boss", 1),)),
            ],
        )
        self.config["route"]["destination_id"] = 4715
        with self.assertRaisesRegex(ValueError, "native route"):
            self.load()

    def test_henchmen_need_full_single_native_final_but_nox_is_not_credited(self):
        self.use_nox_henchmen()
        authority = self.load()
        win = groups.winning_targets
        self.assertEqual(win(71, self.event, authority, self.run), {5715, 5716, 5717})
        roster = self.event["original_monsters"]
        for change in (
            {"original_monsters": roster[-1:]},
            {"original_monsters": roster[:-1]},
            {"original_monsters": roster[:4]},
            {"original_monsters": roster[4:]},
            {"original_monsters": roster[:-2] + [(7, 5716), roster[-1]]},
            {"completed_dungeon_id": 201},
            {"fight_id": 72},
        ):
            with self.subTest(change=change):
                self.assertFalse(win(71, self.event | change, authority, self.run))
        for change in (
            {"context_route_key": "native_dungeon_201"},
            {"context_policy_version": 2},
            {"catalog_hash": "foreign"},
            {"branch_key": "alternate"},
        ):
            with self.subTest(change=change):
                self.assertFalse(win(71, self.event, authority, self.run | change))
