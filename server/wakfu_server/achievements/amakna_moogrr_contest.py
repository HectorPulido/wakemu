"""Replace the beauty minigame with one ordinary, owner-bound Moogrr fight.

The original 4252 sign-up opens the fight. Only its normal settlement can
advance 8804, leaving the native 8805 conversation with Old Joe intact.
"""

import struct

from .pandalucia_ghost_ambush import SOURCE_TYPE

BINDING = "amakna-4252-moogrr-contest"
MAP = 1134
ACTOR = -2251799934994785
REFERENCE = 4785
ACTION = 994
NODE, CHOICE = 4292, 10599
CHOICE_BODY = struct.pack(">ii", NODE, CHOICE)
NATIVE_GATE = (
    "IsAchievementRunning(4250) and IsAchievementRunning(4252) "
    "and not IsAchievementObjectiveComplete(8804)"
)
SOURCE = dict(
    type=SOURCE_TYPE,
    id=CHOICE,
    map_id=MAP,
    auto=False,
    actor_id=ACTOR,
    reference_id=REFERENCE,
    action_id=ACTION,
    node_id=NODE,
    choice_id=CHOICE,
)


def validate_binding(row):
    if (
        (row["id"], row["quest_id"], row["objective_id"]) != (BINDING, 4252, 8804)
        or row["mode"] != "encounter"
        or row["native_occupation_ms"] != 0
        or row["scenario"] is not None
        or row["approaches"] != []
        or row["source"] != SOURCE
        or row["action"]
        != {"criterion": NATIVE_GATE + " and not IsHero()", "effects": []}
        or row["roster"] != [{"reference": 4757, "count": 1}]
    ):
        raise ValueError(
            "Moogrr contest lost its original sign-up or reviewed opponent"
        )


def validate_native_source():
    from wakfu_server.npc_dialogue import catalog

    native = catalog()
    speaker = next((r for r in native["speakers"] if r["ref"] == REFERENCE), None)
    node = native["node_index"].get(NODE)
    if (
        speaker is None
        or speaker["actions"] != [{"type": 4, "id": ACTION, "criteria": ""}]
        or node is None
        or " ".join(node["criteria"].split()) != NATIVE_GATE
        or not any(
            c["id"] == CHOICE and c["type"] == 7 and not c["criteria"]
            for c in node["choices"]
        )
    ):
        raise ValueError("Moogrr contest lost its installed dialogue source")


def accepted(session, character, body, packets):
    from wakfu_server.npc_dialogue import NODE_RESPONSE

    return (
        (character["map_id"], character["instance_id"]) == (MAP, 0)
        and body == CHOICE_BODY
        and getattr(session, "quest_conversation_actor_id", None) == ACTOR
        and session.node_id is None
        and (NODE_RESPONSE, struct.pack(">i", 0)) in packets
    )


def start(store, groups, account_id, generation, location, session, body, packets):
    from wakfu_server import quest_npc
    from wakfu_server.ecology_feedback import information
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.paid_containers import _leased_owner
    from . import conversation, source_quest_encounters as source

    if not accepted(session, location, body, packets):
        raise ValueError("The Moogrr contest requires an accepted sign-up")
    row = next((r for r in source._all_bindings() if r["id"] == BINDING), None)
    if row is None:
        raise ValueError("The Moogrr contest is unavailable")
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
            raise ValueError("The Moogrr contest is unavailable")
        speaker, placement = quest_npc._row(db, ACTOR, published)
        if (
            (current["map_id"], current["instance_id"]) != (MAP, 0)
            or speaker["reference_id"] != REFERENCE
            or speaker["action_ids"] != [ACTION]
            or [NODE, CHOICE, 0] not in placement["graph"]
            or not quest_npc._nearby_placement(current, speaker, placement)
            or source._eligible(db, store, current, row) is None
        ):
            raise ValueError("The Moogrr contest requires the current contract stage")
        result = source._finish_action(db, store, groups, current, row)
        result["packets"].append(
            information(
                "A battle replaces the beauty minigame. Defeat the Moogrr, "
                "then report to Old Joe. If you lose, sign up here again."
            )
        )
        return result
