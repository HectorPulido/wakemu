"""Award Jacky's hidden Nyl acknowledgement from the accepted dungeon reply."""

from copy import deepcopy

from . import conversation, mission_dependencies, storage

QUEST = 2961
OBJECTIVE = 6185
PREDECESSOR = 2910
NODE = 3456
CHOICE = 8978
REFERENCE = 4017
ACTION = 755
MAP = 1006


def validate(item, definitions, nodes, edges, bindings):
    row = item["row"]
    scope = item.get("dungeon_scope", {})
    definition = definitions.get(QUEST, {})
    choice = next(
        (row for row in nodes.get(NODE, {}).get("choices", []) if row["id"] == CHOICE),
        {},
    )
    if (
        item["hidden_accolade_choice"]
        != dict(quest_id=QUEST, objective_id=OBJECTIVE, node_id=NODE, choice_id=CHOICE)
        or (row["reference_id"], row["action_ids"], row["map_id"])
        != (REFERENCE, [ACTION], MAP)
        or (scope.get("definition_id"), scope.get("template_id")) != (109, 112)
        or (NODE, CHOICE) not in edges
        or (REFERENCE, ACTION, NODE, CHOICE) in bindings
        or choice.get("type") != 8
        or choice.get("criteria")
        != "IsAchievementComplete(2910) and not IsAchievementComplete(2961)"
        or definition.get("native_class") != "aJM"
        or definition.get("aqb") is not True
        or definition.get("aHe") != "False"
        or definition.get("cjI") != ""
        or [(obj["d"], obj["ckc"], obj["cke"], obj["ckf"]) for obj in definition["cjJ"]]
        != [(OBJECTIVE, "", "", [])]
        or definition["cjK"]
        != [
            {
                "aeV": 5,
                "ckk": False,
                "ckl": [19998, 1],
                "d": 4582,
                "native_class": "aJP",
            }
        ]
    ):
        raise ValueError("Invalid native Nyl hidden accolade publication")


def settle(db, store, character, session, definition, row, *, node_id, choice_id):
    """Settle only the exact still-offered edge in the locked dungeon dialogue."""
    binding = conversation.QualifiedConversation(
        QUEST,
        OBJECTIVE,
        REFERENCE,
        ACTION,
        NODE,
        CHOICE,
        conversation.placement_signature(row),
        conversation._digest(definition),
    )
    fact = conversation.authorize_fact(
        character,
        row,
        session,
        binding,
        definition,
        node_id=node_id,
        choice_id=choice_id,
    )
    before = storage.load_locked(db, character["id"])
    predecessor_date = before["completion_dates"].get(str(PREDECESSOR))
    if (
        PREDECESSOR not in before["completed"]
        or type(predecessor_date) is not int
        or predecessor_date <= 0
        or QUEST in before["completed"]
        or OBJECTIVE in before["objectives"]
    ):
        raise ValueError("The Nyl acknowledgement requires its earned final handoff")
    if not storage.record_event(db, character["id"], "native-nyl-accolade:2961", fact):
        raise ValueError("The Nyl acknowledgement receipt is missing its progress")

    now_ms = int(store.now().timestamp() * 1000)
    after = deepcopy(before)
    after["objectives"] = sorted(set(after["objectives"]) | {OBJECTIVE})
    after["completed"] = sorted(set(after["completed"]) | {QUEST})
    after["completion_dates"][str(QUEST)] = now_ms
    after["recent"] = (after["recent"] + [dict(id=QUEST, date_ms=now_ms)])[-255:]
    after["running"] = [identity for identity in after["running"] if identity != QUEST]
    after["tracking"] = [
        identity for identity in after["tracking"] if identity != QUEST
    ]
    intents = [(QUEST, definition["cjK"][0])]
    return mission_dependencies.settle(
        db,
        store,
        character,
        before,
        (after, intents, [OBJECTIVE], [QUEST]),
        {QUEST: definition},
        (),
        now_ms=now_ms,
    )
