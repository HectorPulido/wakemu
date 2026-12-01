import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from wakfu_server import native_quest_complex_loot as loot, native_scoped_quest_loot


class FinalDungeonQuestLootTests(unittest.TestCase):
    def setUp(self):
        self.row = next(
            row
            for row in loot.contracts()
            if row["id"] == "zinit-kralaboss-mollusky-egg-v1"
        )
        self.encounter = {
            "fight_id": 113,
            "instance_id": 56,
            "party_id": 73,
            "context_route_key": "native_dungeon_34",
            "context_policy_version": 5,
            "start_map_id": 466,
            "definition_id": 34,
            "template_id": 56,
            "room_order": 3,
            "encounter_scope": "main",
            "player_team": 0,
            "team": 0,
        }
        self.authority = {
            "running": [3220],
            "completed": [],
            "objectives": [6728, 6729, 6730],
            "active": [3220],
        }
        self.originals = [{"id": -15, "ref": 4240}, {"id": -16, "ref": 4237}]
        self.configuration = {
            "topology": {"rooms": [{"order": 1}, {"order": 2}, {"order": 3}]},
            "compiled_plan": {
                "rooms": [
                    {
                        "order": 3,
                        "monsters": [
                            {"ref_id": 4240, "count": 1, "role": "boss"},
                            {"ref_id": 4237, "count": 1, "role": "monster"},
                        ],
                    }
                ]
            },
        }
        self.fight = SimpleNamespace(
            id=113,
            phase="finished",
            winner=0,
            actors={
                row["id"]: SimpleNamespace(team=1, hp=0, controlled=False)
                for row in self.originals
            },
            events=[{"kind": "death", "actor_id": row["id"]} for row in self.originals],
        )
        self.db = Mock()
        self.reward = {"snapshot": {"context": {"winner_team": 0}}}
        self.held_dark_purple = False

    def execute(self, query, params):
        if "combat_fight_participants" in query:
            self.assertEqual(params, (29, 113))
            row = self.encounter
        elif "character_achievement_authority" in query:
            self.assertEqual(params, (56, 73, 29))
            row = {"snapshot": self.authority} if self.authority is not None else None
        elif "dungeon_room_spawn_receipts" in query:
            self.assertEqual(params, (56, 3, self.encounter["start_map_id"]))
            row = {"members": self.originals}
        elif "fight_reward_policy_receipts" in query:
            self.assertEqual(params, (113, 29))
            row = self.reward
        elif "character_quest_items" in query:
            self.assertEqual(params, (29, 26342))
            row = {"?column?": 1} if self.held_dark_purple else None
        else:
            self.fail(query)
        return Mock(fetchone=Mock(return_value=row))

    def permission(self, *, fight=None, original_monsters=None):
        self.db.execute.side_effect = self.execute
        with (
            patch(
                "wakfu_server.dungeon_runtime_config.pinned_configuration",
                return_value=self.configuration,
            ),
            patch(
                "wakfu_server.combat_drops.native_drop_catalog",
                return_value={"monsters": {self.row["monster_reference"]: []}},
            ),
            patch.object(loot, "validate_native") as validate_native,
        ):
            result = loot.permission(
                self.db,
                113,
                29,
                fight=fight,
                original_monsters=original_monsters,
            )
            self.assertEqual(
                validate_native.call_count, len(result["rows"]) if result else 0
            )
            return result

    def test_final_qualified_victory_earns_native_loot_authority(self):
        live = self.permission(fight=self.fight, original_monsters=self.originals)
        self.assertEqual(live["rows"][0]["item_reference"], 21600)
        self.assertEqual(live["rows"][0]["monster_reference"], 4240)
        self.assertEqual(live, self.permission())

    def test_selachii_egg_requires_both_species_and_genuine_final_victory(self):
        self.row = next(
            row
            for row in loot.contracts()
            if row["id"] == "zinit-royal-selachii-egg-v1"
        )
        self.encounter.update(
            context_route_key="native_dungeon_41",
            context_policy_version=4,
            start_map_id=467,
            definition_id=41,
            template_id=39,
        )
        self.authority.update(running=[3222], active=[3222], objectives=[6734, 6735])
        self.originals[0]["ref"] = 4244
        self.originals[1]["ref"] = 4242
        self.configuration["compiled_plan"]["rooms"][0]["monsters"] = [
            {"ref_id": 4244, "count": 1, "role": "boss"},
            {"ref_id": 4242, "count": 1, "role": "monster"},
        ]
        live = self.permission(fight=self.fight, original_monsters=self.originals)
        self.assertEqual(live["rows"][0]["item_reference"], 21694)
        for objectives in ([6734], [6735], [6734, 6735, 6736]):
            with (
                self.subTest(objectives=objectives),
                patch.dict(self.authority, {"objectives": objectives}),
            ):
                self.assertIsNone(
                    self.permission(fight=self.fight, original_monsters=self.originals)
                )
        with patch.object(
            self.fight,
            "events",
            self.fight.events + [{"kind": "administrative_outcome"}],
        ):
            self.assertIsNone(
                self.permission(fight=self.fight, original_monsters=self.originals)
            )

    def test_wrong_phase_and_ineligible_party_member_do_not_receive_egg(self):
        for gate in (
            {"room_order": 2},
            {"encounter_scope": "optional"},
            {"team": 1},
            {"definition_id": 35},
        ):
            with self.subTest(gate=gate), patch.dict(self.encounter, gate):
                self.assertIsNone(
                    self.permission(fight=self.fight, original_monsters=self.originals)
                )
        for objectives in ([6728, 6729], [6728, 6729, 6730, 6731]):
            with (
                self.subTest(objectives=objectives),
                patch.dict(self.authority, {"objectives": objectives}),
            ):
                self.assertIsNone(
                    self.permission(fight=self.fight, original_monsters=self.originals)
                )
        self.authority = None
        self.assertIsNone(
            self.permission(fight=self.fight, original_monsters=self.originals)
        )

    def test_3010_mimilk_requires_native_effective_band_for_live_and_replay(self):
        self.row = next(row for row in loot.contracts() if row["quest_id"] == 3010)
        self.encounter.update(
            context_route_key="native_dungeon_137",
            context_policy_version=4,
            start_map_id=493,
            definition_id=137,
            template_id=140,
        )
        self.authority.update(running=[3010], active=[3010], objectives=[6354])
        self.originals[0]["ref"] = 4758
        self.originals[1]["ref"] = 4757
        self.configuration["compiled_plan"]["rooms"][0]["monsters"] = [
            {"ref_id": 4758, "count": 1, "role": "boss"},
            {"ref_id": 4757, "count": 1, "role": "monster"},
        ]
        player = SimpleNamespace(effective_level=50)
        self.fight.actors[29] = player
        snapshot = {"character_id": 29, "player": True, "level": 50}
        self.reward["snapshot"]["context"]["winners"] = [snapshot]
        for level in (35, 36, 50, 51):
            with self.subTest(level=level):
                player.effective_level = snapshot["level"] = level
                live = self.permission(
                    fight=self.fight, original_monsters=self.originals
                )
                self.assertEqual(live, self.permission())
                if 36 <= level <= 50:
                    self.assertEqual(live["rows"][0]["item_reference"], 20802)
                else:
                    self.assertIsNone(live)

    def test_missing_original_death_operator_or_wrong_winner_are_rejected(self):
        self.assertIsNone(
            self.permission(fight=self.fight, original_monsters=self.originals[1:])
        )
        with patch.object(self.fight, "events", self.fight.events[1:]):
            self.assertIsNone(
                self.permission(fight=self.fight, original_monsters=self.originals)
            )
        with patch.object(
            self.fight,
            "events",
            self.fight.events + [{"kind": "administrative_outcome"}],
        ):
            self.assertIsNone(
                self.permission(fight=self.fight, original_monsters=self.originals)
            )
        self.reward = {"snapshot": {"context": {"winner_team": 1}}}
        self.assertIsNone(self.permission())

    def test_forfut_can_retry_the_loot_after_earning_the_dungeon_objective(self):
        self.row = next(
            row for row in loot.contracts() if row["id"] == loot.FORFUT_DARK_PURPLE
        )
        self.encounter.update(
            context_route_key="native_dungeon_49",
            start_map_id=330,
            definition_id=49,
            template_id=47,
        )
        self.authority.update(running=[4277], active=[4277], objectives=[8879, 8883])
        self.originals[0]["ref"] = 1836
        self.configuration["compiled_plan"]["rooms"][0]["monsters"][0]["ref_id"] = 1836
        self.fight.actors[29] = SimpleNamespace(effective_level=95)
        event = dict(fight=self.fight, original_monsters=self.originals)
        self.assertEqual(self.permission(**event)["rows"][0]["item_reference"], 26342)
        self.held_dark_purple = True
        self.assertIsNone(self.permission(**event))
        self.held_dark_purple = False
        self.authority["objectives"].append(8887)
        self.assertIsNone(self.permission(**event))

    def test_forfut_valid_operator_victory_permits_only_qualified_party_owners(self):
        self.row = next(
            row for row in loot.contracts() if row["id"] == loot.FORFUT_DARK_PURPLE
        )
        self.encounter.update(
            context_route_key="native_dungeon_49",
            start_map_id=330,
            definition_id=49,
            template_id=47,
            account_id=55,
        )
        self.authority.update(running=[4277], active=[4277], objectives=[8879])
        self.originals[0]["ref"] = 1836
        self.configuration["compiled_plan"]["rooms"][0]["monsters"][0]["ref_id"] = 1836
        recipient = SimpleNamespace(
            controlled=True, owner_id=55, team=0, effective_level=95
        )
        issuer = SimpleNamespace(controlled=True, owner_id=56, team=0)
        self.fight.actors.update({29: recipient, 30: issuer})
        self.fight.events = [
            dict(
                kind="administrative_outcome",
                command="!winfight",
                account_id=56,
                character_id=30,
                winner=0,
            ),
        ]
        check = dict(fight=self.fight, original_monsters=self.originals)
        self.assertEqual(self.permission(**check)["rows"][0]["item_reference"], 26342)
        for invalid in (
            patch.object(recipient, "owner_id", 57),
            patch.object(recipient, "team", 1),
            patch.object(recipient, "effective_level", 96),
            patch.object(issuer, "owner_id", 55),
            patch.object(issuer, "pve_withdrawn", True, create=True),
            patch.object(self.fight.actors[self.originals[0]["id"]], "hp", 1),
            patch.dict(self.authority, objectives=[]),
        ):
            with invalid:
                self.assertIsNone(self.permission(**check))
        with patch.dict(self.encounter, room_order=2):
            self.assertIsNone(self.permission(**check))
        self.held_dark_purple = True
        self.assertIsNone(self.permission(**check))

    def test_nyl_requires_original_final_victory_and_active_unfinished_assembly(self):
        self.row = next(
            row for row in loot.contracts() if row["monster_reference"] == 3971
        )
        self.encounter.update(
            context_route_key="native_dungeon_110",
            start_map_id=1054,
            definition_id=110,
            template_id=113,
        )
        self.authority.update(running=[2907], active=[2907], objectives=[])
        self.originals[0]["ref"] = 3971
        self.originals[1]["ref"] = 3968
        self.configuration["compiled_plan"]["rooms"][0]["monsters"] = [
            {"ref_id": 3971, "count": 1, "role": "boss"},
            {"ref_id": 3968, "count": 1, "role": "monster"},
        ]
        live = self.permission(fight=self.fight, original_monsters=self.originals)
        self.assertEqual(
            {row["item_reference"] for row in live["rows"]}, set(range(20435, 20440))
        )
        self.assertIsNone(self.permission())
        for patch_values in ({"objectives": [5912]}, {"running": [], "active": []}):
            with patch.dict(self.authority, patch_values):
                self.assertIsNone(
                    self.permission(fight=self.fight, original_monsters=self.originals)
                )
        with patch.object(
            self.fight,
            "events",
            self.fight.events + [{"kind": "administrative_outcome"}],
        ):
            self.assertIsNone(
                self.permission(fight=self.fight, original_monsters=self.originals)
            )

    def test_nyl_public_arch_requires_the_published_native_habitat_birth(self):
        original = {"id": -45, "ref": 3972}
        group = dict(
            map_id=999,
            group_id=34,
            members=[original],
            revision=2,
            team=0,
            account_id=55,
            snapshot=dict(running=[2907], active=[2907], completed=[], objectives=[]),
        )
        fight = SimpleNamespace(
            id=113,
            phase="finished",
            winner=0,
            actors={
                29: SimpleNamespace(controlled=True, owner_id=55, team=0),
                -45: SimpleNamespace(controlled=False, team=1, hp=0),
            },
            events=[{"kind": "death", "actor_id": -45}],
        )
        birth = {"qualified": True}

        def execute(query, parameters):
            if "combat_groups" in query:
                self.assertEqual(parameters[:2], (29, 113))
                return Mock(fetchone=Mock(return_value=group))
            self.assertIn("p.published_at_ms IS NOT NULL", query)
            self.assertEqual(parameters, (999, 34, 82201, -45, 3972))
            return Mock(fetchone=Mock(return_value=birth))

        self.db.execute.side_effect = execute
        with (
            patch(
                "wakfu_server.combat_drops.native_drop_catalog",
                return_value={"monsters": {3972: []}},
            ),
            patch.object(loot, "validate_native"),
        ):
            result = loot.public_group_permission(
                self.db, 113, 29, fight=fight, original_monsters=[original]
            )
            self.assertEqual(
                {row["item_reference"] for row in result["rows"]},
                set(range(20435, 20440)),
            )
            self.assertEqual(
                loot.validate_context(result)["route_key"], "public-group-999"
            )
            with patch.object(
                fight, "events", fight.events + [{"kind": "administrative_outcome"}]
            ):
                self.assertIsNone(
                    loot.public_group_permission(
                        self.db, 113, 29, fight=fight, original_monsters=[original]
                    )
                )
            fight.actors[30] = SimpleNamespace(controlled=True, owner_id=56, team=0)
            fight.events = [
                dict(
                    kind="administrative_outcome",
                    command="!winfight",
                    account_id=56,
                    character_id=30,
                    winner=0,
                )
            ]
            self.assertEqual(
                result,
                loot.public_group_permission(
                    self.db, 113, 29, fight=fight, original_monsters=[original]
                ),
            )
            birth = None
            self.assertIsNone(
                loot.public_group_permission(
                    self.db, 113, 29, fight=fight, original_monsters=[original]
                )
            )

    def test_scoped_operator_loot_keeps_the_exact_published_archmonster_origin(self):
        row = next(
            row
            for row in loot.contracts()
            if row["monster_reference"] == 4269 and row["item_reference"] == 22121
        )
        group = {"map_id": 1120, "group_id": 35, "revision": 4}
        roster = {-23: 4269}
        owner = SimpleNamespace(owner_id=12, team=0, controlled=True)
        fight = SimpleNamespace(
            phase="finished",
            winner=0,
            actors={29: owner},
            events=[
                dict(
                    kind="administrative_outcome",
                    command="!winfight",
                    account_id=12,
                    character_id=29,
                    winner=0,
                )
            ],
        )
        birth = self.db.execute.return_value.fetchone
        birth.return_value = {"published": True}
        self.assertTrue(
            native_scoped_quest_loot.qualifies(self.db, row, group, roster, fight=fight)
        )
        self.assertEqual(
            self.db.execute.call_args.args[1], (1120, 35, -1045, 80601, -23, 4269)
        )
        birth.return_value = None
        self.assertFalse(
            native_scoped_quest_loot.qualifies(self.db, row, group, roster, fight=fight)
        )
        birth.return_value = {"published": True}
        owner.owner_id = 33
        self.db.execute.reset_mock()
        self.assertFalse(
            native_scoped_quest_loot.qualifies(self.db, row, group, roster, fight=fight)
        )
        self.db.execute.assert_not_called()


if __name__ == "__main__":
    unittest.main()
