"""The guard's accepted portrait handoff issues the native unofficial copy."""

from wakfu_server import dungeon_criteria
from wakfu_server.dungeon_achievement_authority import queries_from_state

from . import conversation, mission_toolkit

QUEST, HANDOFF = 5714, 11698
HIDDEN, RECORD = 5722, 11722
EDGE = (7273, 15502)
HQ, GUARD, ACTION = 1244, 1548, 127
HIDDEN_SHA256 = "926ee8cb35de8d867fd2ce22b6216680c1170212f82aa3a3e2998f281df517b7"


def add_reward(db, store, character, before, planned, fact, *, now_ms):
    """Add 5722 to the accepted handoff's existing transaction and outbox."""
    after, intents, objectives, completed = planned
    if (
        fact.get("kind") != "qualified_native_quest_conversation_v1"
        or (fact.get("quest_id"), fact.get("objective_id")) != (QUEST, HANDOFF)
        or (fact.get("node_id"), fact.get("choice_id")) != EDGE
        or (fact.get("character_id"), fact.get("account_id"))
        != (character["id"], character["account_id"])
        or (fact.get("reference_id"), fact.get("action_id")) != (GUARD, ACTION)
        or character.get("map_id") != HQ
        or character.get("instance_id") != 0
        or objectives != [HANDOFF]
        or HANDOFF not in after["objectives"]
    ):
        raise ValueError("The portrait copy requires its exact accepted guard handoff.")
    definitions = mission_toolkit.definitions(db, {"bindings": [{"quest_id": HIDDEN}]})
    native = definitions[HIDDEN]
    if conversation._digest(native) != HIDDEN_SHA256:
        raise ValueError("The original portrait copy contract is unavailable.")
    if not dungeon_criteria.evaluate(
        store,
        native["cjI"],
        character=character,
        now_ms=now_ms,
        queries=queries_from_state(before, now_ms=now_ms),
    ):
        raise ValueError("The portrait copy is unavailable for this guard audience.")
    if HIDDEN in before["completed"]:
        return definitions
    # Native 11722 has no automatic condition. The owner's accepted final
    # guard choice is its explicit event, using the pre-handoff native gate.
    after["objectives"] = sorted(set(after["objectives"]) | {RECORD})
    after["completed"] = sorted(set(after["completed"]) | {HIDDEN})
    after["running"] = [identity for identity in after["running"] if identity != HIDDEN]
    after["tracking"] = [
        identity for identity in after["tracking"] if identity != HIDDEN
    ]
    after["completion_dates"][str(HIDDEN)] = now_ms
    after["recent"] = (after["recent"] + [dict(id=HIDDEN, date_ms=now_ms)])[-255:]
    intents.extend((HIDDEN, reward) for reward in native["cjK"])
    objectives.append(RECORD)
    completed.append(HIDDEN)
    return definitions
