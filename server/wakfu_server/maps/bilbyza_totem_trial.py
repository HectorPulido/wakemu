"""Admission and journal facts for Wakemu's original beacon survey."""

ROUTE = "quest-map-833-22139-1632"
PROFILE = "bilbyza-totem-survey"
PARENT = 1268
PREREQUISITE = 1267


def eligible(authority):
    return authority["IsAchievementRunning"](PARENT) and authority[
        "IsAchievementComplete"
    ](PREREQUISITE)


def offers_private_entry(store, character):
    from wakfu_server.dungeon_achievement_authority import queries

    return eligible(queries(store, character["id"]))


def require_owner(db, character):
    from wakfu_server.achievements import storage
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    if not eligible(queries_from_state(storage.load_locked(db, character["id"]))):
        raise ValueError(
            "The totem survey requires an active hunt and its introduction."
        )


def opened(db, store, character):
    from wakfu_server.achievements import mission_toolkit

    require_owner(db, character)
    return mission_toolkit.settle(
        db,
        store,
        character,
        "bilbyza-totem-survey-admission",
        "owned_trial_entered",
        833,
    )
