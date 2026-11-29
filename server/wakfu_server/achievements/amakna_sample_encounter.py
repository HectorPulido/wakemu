"""Original personal sample encounter on an installed Gobballfield trigger."""

from wakfu_server import native_interactive_activation


BINDING = "amakna-4269-mutant-sample"
MAP_ID = 1134
OBJECT_ID = 30703
QUEST_ID = 4269
OBJECTIVE_ID = 8839
ITEM_REFERENCE = 26331
ROSTER = [{"reference": 95, "count": 1}]
CRITERION = (
    "IsAchievementRunning(4268) and IsAchievementRunning(4269) "
    "and not IsAchievementObjectiveComplete(8839) and not IsHero()"
)


def validate_binding(row):
    entry = row["source"]
    if (
        (entry["map_id"], entry["id"], entry["x"], entry["y"], entry["z"])
        != (MAP_ID, OBJECT_ID, 149, -23, 0)
        or entry["type"] != "PositionTrigger"
        or row["quest_id"] != QUEST_ID
        or row["objective_id"] != OBJECTIVE_ID
        or row["roster"] != ROSTER
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["action"]
        != dict(wire_action=5, parameter=0, criterion=CRITERION, effects=[])
        or row["activation_cells"] != native_interactive_activation.decode(entry)
    ):
        raise ValueError(
            "Gobballfield sample differs from its reviewed owned encounter"
        )


def owns_group(db, character, members, key):
    from .source_quest_encounters import SCHEMA

    if tuple(key[:2]) != (MAP_ID, 0) or character["map_id"] != MAP_ID:
        return False
    row = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character["id"], f"quest-source-actor:{-members[0]['id']}"),
    ).fetchone()
    if row is None or row["payload"].get("binding") != BINDING:
        return False
    payload = row["payload"]
    if (
        payload.get("schema") != SCHEMA
        or payload.get("owner") != character["id"]
        or payload.get("group_key") != list(key)
        or payload.get("members") != list(members)
    ):
        raise ValueError("Gobballfield sample ownership receipt changed")
    return True


def requires_normal_victory(db, character_id, fight_id):
    from .source_quest_encounters import SCHEMA

    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND "
            "event_key=%s AND payload->>'schema'=%s AND payload->>'binding'=%s",
            (character_id, f"quest-source-fight:{fight_id}", SCHEMA, BINDING),
        ).fetchone()
        is not None
    )


def award_sample(db, store, character):
    from . import rewards

    # The native quest item lives in quest inventory, even with a full bag.
    return rewards._item(db, store, character, ITEM_REFERENCE, 1)
