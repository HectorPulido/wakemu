import unittest
from unittest.mock import Mock, patch

from wakfu_server import craft_catalog, craft_planner, crafting, quest_inventory
from wakfu_server.achievements import zwombbit_laboratory


class ZwombbitLaboratoryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = craft_catalog.load_catalog()
        cls.bench = cls.catalog.resolve_table(593, 20108)

    def setUp(self):
        self.db = Mock()
        self.owner = dict(
            id=41, account_id=5, map_id=593, instance_id=0, level=121, quest_items=[]
        )

    def recipe(self, recipe_id, *, owner=None, bench=None):
        return crafting._recipe(
            self.catalog,
            self.bench if bench is None else bench,
            recipe_id,
            db=self.db,
            account_id=5,
            character=self.owner if owner is None else owner,
        )

    def test_authenticates_all_five_recipes_against_the_current_character_journal(self):
        for recipe_id, (quest, product) in zwombbit_laboratory.RECIPES.items():
            completed = [1567, 1568] if quest == 1569 else []
            with (
                self.subTest(recipe=recipe_id),
                patch.object(
                    zwombbit_laboratory.storage,
                    "load_locked",
                    return_value=dict(running=[quest], completed=completed),
                ) as progress,
            ):
                recipe = self.recipe(recipe_id)
                self.assertEqual(
                    recipe["products"], [{"item_id": product, "quantity": 1}]
                )
                progress.assert_called_once_with(self.db, self.owner["id"])

    def test_rejects_ineligible_position_level_or_quest_at_the_native_station(self):
        with patch.object(zwombbit_laboratory.storage, "load_locked") as progress:
            for overrides in (
                {"account_id": 6},
                {"instance_id": 7},
                {"level": 120, "effective_level": 155},
                {"map_id": 1390},
            ):
                with self.subTest(overrides=overrides), self.assertRaises(ValueError):
                    self.recipe(3425, owner=dict(self.owner, **overrides))
            progress.assert_not_called()
            progress.return_value = dict(running=[], completed=[1567])
            with self.assertRaisesRegex(ValueError, "running quest"):
                self.recipe(3425)
            progress.return_value = dict(running=[1569], completed=[1567])
            with self.assertRaisesRegex(ValueError, "report must be completed"):
                self.recipe(3428)

    def test_ordinary_recipe_keeps_the_existing_path_without_quest_authority(self):
        with patch.object(zwombbit_laboratory.storage, "load_locked") as progress:
            self.assertEqual(
                self.recipe(2047, bench=self.catalog.definitions[72])["recipe_id"], 2047
            )
        progress.assert_not_called()

    def test_full_bags_pay_actual_ingredients_and_deliver_only_personal_output(self):
        container = dict(uid=101, character_id=41, kind=0, capacity=2)
        items = [
            dict(
                uid=2,
                character_id=41,
                reference=17275,
                quantity=13,
                container=101,
                slot=0,
            ),
            dict(
                uid=3,
                character_id=41,
                reference=17336,
                quantity=9,
                container=101,
                slot=1,
            ),
        ]
        recipe = self.catalog.recipes[3425]
        options = dict(character_id=41, items=items, containers=[container], builds=[])
        plan = craft_planner.plan(
            self.catalog,
            3425,
            1,
            quest_products=zwombbit_laboratory.quest_products(recipe, self.owner),
            **options,
        )
        self.assertEqual(
            plan["consumed"], [{"uid": 2, "quantity": 12}, {"uid": 3, "quantity": 8}]
        )
        self.assertEqual(
            plan["product_placements"],
            [{"reference": 17582, "quantity": 1, "quest_item": True}],
        )
        self.assertEqual([row["quantity"] for row in plan["final_items"]], [1, 1])
        with patch.object(
            quest_inventory, "grant", return_value={"quest_packet": (13879, b"receipt")}
        ) as grant:
            packets = crafting._apply_inventory(
                self.db, 41, {"inventory_items": items}, plan
            )
        grant.assert_called_once_with(self.db, 41, 17582, 1)
        self.assertEqual([opcode for opcode, _ in packets], [12470, 12470, 13879])
        self.assertEqual(self.db.execute.call_count, 2)
        self.assertTrue(
            all(
                call.args[0].startswith("UPDATE inventory_items")
                for call in self.db.execute.call_args_list
            )
        )
        with self.assertRaisesRegex(ValueError, "full personal quest crafting output"):
            craft_planner.plan(
                self.catalog, 3425, 1, quest_products={17582: 99}, **options
            )
