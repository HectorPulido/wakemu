"""Offer a personal ordinary ambush after the selected Ghost's fight reply."""

import struct

BINDING = "pandalucia-4673-ghost-ambush"
SOURCE_TYPE = "NpcDialogueChoice"
MAP = 1252
ACTOR = -2251799935305092
REFERENCE = 5092
ACTION = 1108
NODE = 4686
CHOICE = 11545
QUEST = 4673
RITUAL = 9665
BRIEFING = 9666
OBJECTIVE = 9667
ENEMY = 5093
CRITERION = (
    "IsAchievementRunning(4673) and IsAchievementObjectiveComplete(9665) "
    "and IsAchievementObjectiveComplete(9666) "
    "and not IsAchievementObjectiveComplete(9667)"
)
CHOICE_BODY = struct.pack(">ii", NODE, CHOICE)


def validate_binding(row):
    """Pin the one selected dialogue edge and its reviewed ordinary roster."""
    if (
        row["id"] != BINDING
        or row["quest_id"] != QUEST
        or row["objective_id"] != OBJECTIVE
        or row["mode"] != "encounter"
        or row["native_occupation_ms"] != 0
        or row["scenario"] is not None
        or row["approaches"] != []
        or row["action"] != {"criterion": CRITERION, "effects": []}
        or row["roster"] != [{"reference": ENEMY, "count": 1}]
        or row["source"]
        != {
            "type": SOURCE_TYPE,
            "id": CHOICE,
            "map_id": MAP,
            "auto": False,
            "actor_id": ACTOR,
            "reference_id": REFERENCE,
            "action_id": ACTION,
            "node_id": NODE,
            "choice_id": CHOICE,
        }
    ):
        raise ValueError("Ghost ambush differs from its reviewed dialogue source")


def validate_native_source():
    from wakfu_server.npc_dialogue import catalog

    native = catalog()
    speaker = next((r for r in native["speakers"] if r["ref"] == REFERENCE), None)
    node = native["node_index"].get(NODE)
    if (
        speaker is None
        or speaker["actions"] != [{"type": 4, "id": ACTION, "criteria": ""}]
        or node is None
        or not any(
            choice["id"] == CHOICE and choice["type"] == 10
            for choice in node["choices"]
        )
    ):
        raise ValueError("Ghost ambush lost its installed speaker or fight choice")


def accepted(session, character, body, packets):
    """Match a terminal native response from the already accepted physical choice."""
    from wakfu_server.npc_dialogue import NODE_RESPONSE

    return (
        character["map_id"] == MAP
        and character["instance_id"] == 0
        and body == CHOICE_BODY
        and getattr(session, "quest_conversation_actor_id", None) == ACTOR
        and session.node_id is None
        and (NODE_RESPONSE, struct.pack(">i", 0)) in packets
    )


def start(store, groups, account_id, generation, location, session, body, packets):
    """Recheck the selected placement before reserving its own ordinary group."""
    from wakfu_server import quest_npc
    from wakfu_server.achievements import (
        conversation,
        source_quest_encounters as source,
    )
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.paid_containers import _leased_owner

    if not accepted(session, location, body, packets):
        raise ValueError("The Ghost ambush requires its accepted fight choice")
    row = next((r for r in source._all_bindings() if r["id"] == BINDING), None)
    if row is None:
        raise ValueError("The Ghost ambush is unavailable")
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        current = store.character(account_id, location["id"], db)
        _guard(db, current["id"])
        published = quest_npc.publication(db)
        if (
            published is None
            or conversation._digest(published[0]) != session.quest_publication_sha256
            or source._publication(db, row) is None
        ):
            raise ValueError("The Ghost ambush is unavailable")
        speaker, placement = quest_npc._row(db, ACTOR, published)
        if (
            current["map_id"] != MAP
            or current["instance_id"] != 0
            or speaker["reference_id"] != REFERENCE
            or speaker["action_ids"] != [ACTION]
            or [NODE, CHOICE, 0] not in placement["graph"]
            or not quest_npc._nearby_placement(current, speaker, placement)
            or source._eligible(db, store, current, row) is None
        ):
            raise ValueError("The Ghost ambush requires the current owner's ritual")
        return source._finish_action(db, store, groups, current, row)


def owns_group(db, character, monsters, group_key):
    """Use the retained exact group receipt to keep its combat owner-visible."""
    from wakfu_server.achievements import source_quest_encounters as source

    if tuple(group_key[:2]) != (MAP, 0) or character["map_id"] != MAP:
        return False
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], source._spawn_key({"id": BINDING})),
    ).fetchone()
    if saved is None:
        return False
    receipt = saved["payload"]
    return (
        receipt.get("schema") == source.SCHEMA
        and receipt.get("binding") == BINDING
        and receipt.get("owner") == character["id"]
        and receipt.get("group_key") == list(group_key)
        and receipt.get("members") == list(monsters)
    )


def requires_normal_victory(db, character_id, fight_id):
    """Fence the shortcut before it can consume the one real ambush group."""
    from wakfu_server.achievements.source_quest_encounters import SCHEMA

    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND "
            "event_key=%s AND payload->>'schema'=%s AND payload->>'binding'=%s",
            (character_id, f"quest-source-fight:{fight_id}", SCHEMA, BINDING),
        ).fetchone()
        is not None
    )
