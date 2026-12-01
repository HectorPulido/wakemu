"""Qualify the five native quest recipes at the Forbidden Laboratory."""

from . import storage
from wakfu_server import quest_inventory

MAP_ID = 593
DEFINITION_ID = 148
PROFESSION_ID = 82
MINIMUM_LEVEL = 121
RECIPES = {
    3361: (1567, 17579),
    3425: (1567, 17582),
    3426: (1567, 17584),
    3427: (1567, 17583),
    3428: (1569, 17585),
}


def authorize_recipe(db, account_id, character, definition, recipe):
    """Recheck task ownership before the occupation starts or spends items."""
    quest, output = RECIPES[recipe["recipe_id"]]
    if (
        definition.get("definition_id") != DEFINITION_ID
        or definition.get("profession_id") != PROFESSION_ID
        or recipe.get("profession_id") != PROFESSION_ID
        or recipe.get("raw_clT") != f"IsAchievementActive({quest})"
        or recipe.get("raw_cvc") != ""
        or recipe.get("raw_cvd") is not False
        or recipe.get("raw_ckE") != [0]
        or recipe.get("raw_cvf") != [DEFINITION_ID]
        or recipe.get("products") != [{"item_id": output, "quantity": 1}]
        or output not in quest_inventory.REFERENCES
    ):
        raise ValueError("Native laboratory recipe differs from its owned contract")
    if (
        db is None
        or type(account_id) is not int
        or account_id <= 0
        or not isinstance(character, dict)
        or character.get("account_id") != account_id
        or character.get("map_id") != MAP_ID
        or character.get("instance_id") != 0
        or character.get("level", 0) < MINIMUM_LEVEL
    ):
        raise ValueError("Laboratory crafting requires an eligible character on site")
    state = storage.load_locked(db, character["id"])
    if quest not in state["running"] or quest in state["completed"]:
        raise ValueError("Laboratory recipe requires its running quest")
    if quest == 1569 and 1568 not in state["completed"]:
        raise ValueError("The laboratory report must be completed first")


def quest_products(recipe, character):
    """Return the owned quantity for the exact authorized recipe product."""
    if entry := RECIPES.get(recipe["recipe_id"]):
        _, output = entry
        return {output: quest_inventory.quantity(character, (output,))}
    return {}
