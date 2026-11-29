"""Bind the accepted Sylargh conversation to one ordinary personal encounter."""

import struct

from .pandalucia_ghost_ambush import SOURCE_TYPE

BINDING = "sadida-4703-sylargh"
MAP = 1264
ACTOR = -2251799934995143
REFERENCE = 5143
ACTION = 1117
QUEST = 4703
OBJECTIVE = 9770
GRAPH = (
    (4778, 11715, 4780),
    (4778, 11712, 0),
    (4780, 11716, 4781),
    (4781, 11717, 4782),
    (4782, 11718, 0),
)
NODE, CHOICE, _ = GRAPH[-1]
CRITERION = (
    "IsAchievementRunning(4703) and IsAchievementObjectiveComplete(9768) "
    "and not IsAchievementObjectiveComplete(9770)"
)
SOURCE = {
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
ROSTER = [{"reference": 2354, "count": 1}, {"reference": 2351, "count": 1}]
CHOICE_BODY = struct.pack(">ii", NODE, CHOICE)


def validate_binding(row):
    if (
        (row["id"], row["quest_id"], row["objective_id"]) != (BINDING, QUEST, OBJECTIVE)
        or row["mode"] != "encounter"
        or row["native_occupation_ms"] != 0
        or row["scenario"] is not None
        or row["approaches"] != []
        or row["action"] != {"criterion": CRITERION, "effects": []}
        or row["roster"] != ROSTER
        or row["source"] != SOURCE
    ):
        raise ValueError("Sylargh encounter differs from its reviewed dialogue source")


def validate_native_source():
    from wakfu_server.npc_dialogue import catalog

    data = catalog()
    speaker = next((row for row in data["speakers"] if row["ref"] == REFERENCE), None)
    if speaker is None or speaker["actions"] != [
        {"type": 4, "id": ACTION, "criteria": ""}
    ]:
        raise ValueError("Sylargh lost his native dialogue action")
    for (node, choice, _), expected_type in zip(GRAPH, (5, 10, 7, 7, 7)):
        definition = data["node_index"].get(node, {})
        native = next(
            (row for row in definition.get("choices", ()) if row["id"] == choice), None
        )
        if native is None or native["type"] != expected_type:
            raise ValueError("Sylargh lost a native dialogue edge")
        if choice == 11715 and " ".join(native["criteria"].split()) != CRITERION:
            raise ValueError("Sylargh lost the native quest choice gate")


def validate_placement(item):
    row = item["row"]
    if (
        item["choice_encounter"] != BINDING
        or item["quest_id"] != QUEST
        or item["activation_policy"] != "already_running"
        or (row["actor_id"], row["reference_id"], row["map_id"], row["instance_id"])
        != (ACTOR, REFERENCE, MAP, 0)
        or row["action_ids"] != [ACTION]
        or row["dialogue_root"] != GRAPH[0][0]
        or item["graph"] != [list(edge) for edge in GRAPH]
        or item["personal_offer"]["criterion"] != CRITERION
        or not any(
            (c["node_id"], c["choice_id"], c["criterion"]) == (NODE, CHOICE, CRITERION)
            for c in item.get("choice_criteria", ())
        )
    ):
        raise ValueError("Invalid Sylargh dialogue encounter placement")


def accepted(session, character, body, packets):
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
    from wakfu_server import quest_npc
    from wakfu_server.achievements import (
        conversation,
        source_quest_encounters as source,
    )
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.paid_containers import _leased_owner

    if not accepted(session, location, body, packets):
        raise ValueError("Sylargh requires the accepted encounter reply")
    binding = next(
        (row for row in source._all_bindings() if row["id"] == BINDING), None
    )
    if binding is None:
        raise ValueError("The Sylargh encounter is unavailable")
    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account_id, generation, location)
        owner = store.character(account_id, location["id"], db)
        _guard(db, owner["id"])
        published = quest_npc.publication(db)
        if (
            published is None
            or conversation._digest(published[0]) != session.quest_publication_sha256
            or source._publication(db, binding) is None
        ):
            raise ValueError("The Sylargh encounter is unavailable")
        speaker, placement = quest_npc._row(db, ACTOR, published)
        if (
            (owner["map_id"], owner["instance_id"]) != (MAP, 0)
            or speaker["reference_id"] != REFERENCE
            or speaker["action_ids"] != [ACTION]
            or [NODE, CHOICE, 0] not in placement["graph"]
            or not quest_npc._nearby_placement(owner, speaker, placement)
            or source._eligible(db, store, owner, binding) is None
        ):
            raise ValueError(
                "The Sylargh encounter requires the completed royal audience"
            )
        return source._finish_action(db, store, groups, owner, binding)


def owns_group(db, character, monsters, group_key):
    from wakfu_server.achievements import source_quest_encounters as source

    if tuple(group_key[:2]) != (MAP, 0) or character["map_id"] != MAP:
        return False
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], source._spawn_key({"id": BINDING})),
    ).fetchone()
    receipt = {} if saved is None else saved["payload"]
    return (
        receipt.get("schema") == source.SCHEMA
        and receipt.get("binding") == BINDING
        and receipt.get("owner") == character["id"]
        and receipt.get("group_key") == list(group_key)
        and receipt.get("members") == list(monsters)
    )


def requires_normal_victory(db, character_id, fight_id):
    from wakfu_server.achievements.source_quest_encounters import SCHEMA

    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND "
            "event_key=%s AND payload->>'schema'=%s AND payload->>'binding'=%s",
            (character_id, f"quest-source-fight:{fight_id}", SCHEMA, BINDING),
        ).fetchone()
        is not None
    )
