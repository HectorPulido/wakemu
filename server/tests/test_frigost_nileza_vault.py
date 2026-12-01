"""Verify that the Nileza vault can admit its original inert key target."""

from copy import deepcopy
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from wakfu_server import combat_drops, monsters, native_quest_complex_loot
from wakfu_server import owned_story_encounters


PROFILE = (
    Path(__file__).resolve().parents[1]
    / "wakfu_server/maps/owned_story_profiles/frigost-nileza-vault.controller.json"
)


class NilezaVaultAdmissionTests(unittest.TestCase):
    def setUp(self):
        controller = json.loads(PROFILE.read_text())
        self.room = {
            "order": 1,
            "passive_targets": [2392],
            "native_inert_combat_targets": [2392],
        }
        self.configuration = {
            "slug": controller["id"],
            "topology": {
                "asset_map_id": controller["map_id"],
                "owned_story_controller": controller,
                "rooms": [self.room],
            },
        }
        self.monster = monsters.reference(2392)

    def test_native_target_allowed_only_in_the_first_vault_room(self):
        admit = owned_story_encounters.passive_target_admission
        self.assertTrue(admit(self.configuration, 1, 2392, self.monster))

        for field, value in (("asset_map_id", 525), ("quest_id", 1189), ("order", 2)):
            with self.subTest(field=field):
                changed = deepcopy(self.configuration)
                topology = changed["topology"]
                order = 1
                if field == "quest_id":
                    topology["owned_story_controller"]["admission"][field] = value
                elif field == "order":
                    topology["rooms"][0][field] = value
                    order = value
                else:
                    topology[field] = value
                with self.assertRaisesRegex(ValueError, "Passive story target"):
                    admit(changed, order, 2392, self.monster)

    def test_changed_native_book_or_species_cannot_use_the_exception(self):
        admit = owned_story_encounters.passive_target_admission
        for monster in (
            dict(self.monster, native_abilities=[{"id": 7632}]),
            monsters.reference(2388),
        ):
            with self.subTest(reference=monster["ref"]):
                with self.assertRaisesRegex(ValueError, "Passive story target"):
                    admit(self.configuration, 1, 2392, monster)


class NilezaVaultLootTests(unittest.TestCase):
    def test_life_key_keeps_the_exact_one_in_five_native_roll(self):
        (contract,) = [
            row
            for row in native_quest_complex_loot.contracts()
            if row["quest_id"] == 1190 and row["item_reference"] == 15859
        ]
        (drop,) = [
            row
            for row in combat_drops.native_drop_catalog()["monsters"][2388]
            if row["reference_id"] == 15859
        ]
        self.assertEqual((drop["probability"], drop["roll_count"]), (0.2, 1))
        self.assertEqual((drop["quantity_min"], drop["quantity_max"]), (1, 1))

        profile = (
            PROFILE.parents[2]
            / "achievements/mission_profiles/frigost-nileza-vault.json"
        )
        db = Mock()
        db.execute.return_value.fetchone.return_value = {
            "document": json.loads(profile.read_text())
        }
        validate = native_quest_complex_loot.validate_native
        validate(contract, [drop], db=db)
        for modified in (dict(drop, probability=1.0), dict(drop, roll_count=2)):
            with self.assertRaisesRegex(ValueError, "exact native row"):
                validate(contract, [modified], db=db)

    def test_key_contract_rejects_wrong_route_quest_map_or_species(self):
        from wakfu_server.maps import frigost_nileza_vault

        (contract,) = [
            row
            for row in native_quest_complex_loot.contracts()
            if row["id"] == "frigost-nileza-key-of-life-2388-15859"
        ]
        for field, value in (
            ("quest_id", 1189),
            ("map_id", 508),
            ("monster_reference", 2390),
            ("item_reference", 15860),
        ):
            with self.subTest(field=field):
                self.assertFalse(
                    frigost_nileza_vault.qualifies_loot_contract(
                        dict(contract, **{field: value})
                    )
                )
        for field, value in (
            ("route_key", "quest-generic-508-18090-266"),
            ("objective_id", 2311),
        ):
            with self.subTest(consumer_field=field):
                consumer = dict(contract["consumer"], **{field: value})
                self.assertFalse(
                    frigost_nileza_vault.qualifies_loot_contract(
                        dict(contract, consumer=consumer)
                    )
                )

    def test_complex_drop_needs_exact_owned_route_unfinished_objective_and_no_key(self):
        from wakfu_server.maps import frigost_nileza_vault

        contract = next(
            row
            for row in native_quest_complex_loot.contracts()
            if row["id"] == "frigost-nileza-key-of-life-2388-15859"
        )
        encounter = dict(
            context_route_key="quest-generic-524-18090-266",
            start_map_id=524,
            room_order=1,
        )
        configuration = {
            "slug": "frigost-nileza-vault",
            "topology": {
                "asset_map_id": 524,
                "owned_story_controller": {
                    "id": "frigost-nileza-vault",
                    "map_id": 524,
                    "admission": {"quest_id": 1190},
                },
                "rooms": [
                    {
                        "order": 1,
                        "passive_targets": [2392],
                        "native_inert_combat_targets": [2392],
                    }
                ],
            },
        }
        originals = [{"ref": 2392}, {"ref": 2388}, {"ref": 2390}]
        db = Mock()
        db.execute.return_value.fetchone.side_effect = [
            {"snapshot": {}},
            None,
        ]
        authority = {
            "IsAchievementRunning": lambda quest: quest == 1190,
            "IsAchievementObjectiveComplete": lambda objective: False,
        }
        with patch(
            "wakfu_server.dungeon_achievement_authority.queries_from_snapshot",
            return_value=authority,
            create=True,
        ):
            self.assertTrue(
                frigost_nileza_vault.loot_eligible(
                    db,
                    contract,
                    character_id=7,
                    encounter=encounter,
                    configuration=configuration,
                    originals=originals,
                )
            )

            wrong_route = dict(
                encounter, context_route_key="quest-generic-508-18090-266"
            )
            self.assertFalse(
                frigost_nileza_vault.loot_eligible(
                    db,
                    contract,
                    character_id=7,
                    encounter=wrong_route,
                    configuration=configuration,
                    originals=originals,
                )
            )
