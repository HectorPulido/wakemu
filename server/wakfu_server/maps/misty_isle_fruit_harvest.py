"""The original Savanna quest fruit within a leased flora occupation."""

from copy import deepcopy

from wakfu_server.achievements import (
    conversation,
    mission_dependencies,
    mission_progress,
    mission_toolkit,
    storage,
)
from wakfu_server.dungeon_achievement_authority import queries_from_state
from wakfu_server.dungeon_criteria import evaluate

KIND = "misty_isle_odd_fruit"
ACTION = 2332
FRUIT = 32405
QUEST = 5341
OBJECTIVE = 11272
CRITERION = (
    "IsAchievementRunning(5341)\r\nand not IsAchievementObjectiveComplete(11272)"
)
DEFINITION_SHA256 = "496934c48ebdd97adf7992fe8a5630a12225b74550751416f4db959c001b0a66"


def authorize(db, store, character, resource, rule):
    """Verify the one original quest action on a public, mature Astracacia."""
    if (
        (character.get("map_id"), character.get("instance_id")) != (1401, 0)
        or tuple(
            resource.get(key)
            for key in ("map_id", "instance_id", "resource_reference", "stage")
        )
        != (1401, 0, 843, 3)
        or tuple(
            rule.get(key)
            for key in (
                "action_id",
                "profession_id",
                "minimum_level",
                "duration_ms",
                "item_reference",
            )
        )
        != (ACTION, 64, 0, 3000, FRUIT)
        or rule.get("product_references") != [FRUIT]
        or rule.get("criteria") != CRITERION
        or tuple(
            rule.get("raw_getters", {}).get(key)
            for key in ("cvF", "cvG", "cvK", "cvI", "csR", "cmI")
        )
        != (3, 1, 2, True, False, 0.0)
    ):
        raise ValueError("Odd Fruit action differs from its original harvest source")
    from wakfu_server.profession_store import stored_level

    profession = stored_level(db, character["account_id"], 64)
    if profession is None or profession < rule["minimum_level"]:
        raise ValueError("Resource harvest profession requirement not met")
    state = storage.load_locked(db, character["id"])
    if not evaluate(
        store, CRITERION, character=character, queries=queries_from_state(state)
    ):
        raise ValueError(
            "Odd Fruit harvest requires its active quest and unfinished collection"
        )
    return {"kind": KIND, "destination_stage": 3}


def settle(db, store, character, resource, *, token, outcome):
    """Advance the hidden milestone only in the exact successful harvest transaction."""
    if (
        outcome.get("item_reference"),
        outcome.get("quantity"),
        outcome.get("stage"),
    ) != (
        FRUIT,
        1,
        3,
    ):
        raise ValueError("Odd Fruit milestone requires one actual harvested fruit")
    native = mission_toolkit.definitions(db, {"activations": [{"quest_id": QUEST}]})[
        QUEST
    ]
    if conversation._digest(native) != DEFINITION_SHA256:
        raise ValueError("Odd Fruit quest differs from its reviewed native definition")

    # The native client keeps this resource callback objective hidden. Only
    # this particular committed harvest can evaluate it without the UI gate.
    qualified = deepcopy(native)
    objective = next(row for row in qualified["cjJ"] if row["d"] == OBJECTIVE)
    objective["ckc"] = CRITERION
    before = storage.load_locked(db, character["id"])
    now_ms = int(store.now().timestamp() * 1000)
    planned = mission_progress.advance_objective(
        before, qualified, OBJECTIVE, character=character, store=store, now_ms=now_ms
    )
    if planned[2] != [OBJECTIVE]:
        raise ValueError("Odd Fruit harvest did not settle its exact milestone")
    if not storage.record_event(
        db,
        character["id"],
        f"misty-isle-fruit:{token}",
        {
            "quest_id": QUEST,
            "objective_id": OBJECTIVE,
            "action_id": ACTION,
            "resource_uid": resource["resource_uid"],
            "item_reference": FRUIT,
        },
    ):
        raise ValueError(
            "Odd Fruit objective conflicts with its existing harvest proof"
        )
    result = mission_dependencies.settle(
        db, store, character, before, planned, {QUEST: native}, (), now_ms=now_ms
    )
    return result["packets"]
