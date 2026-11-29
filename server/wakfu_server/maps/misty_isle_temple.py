"""Original explicit observations and temple acknowledgments at installed sites."""

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.simple_item_actions import _idle


COMMAND = "!relics"
TEMPLE_QUEST = 5474
HIDDEN_QUEST = 5475
TEMPLE = 1417
DIG = 1421
STEPS = {
    "report": (TEMPLE, (-2, -7, 0), 11347, (11334, 11335, 11336, 11337)),
    "contact": (TEMPLE, (-2, -25, 0), 11353, (11347,)),
    "question": (TEMPLE, (0, -25, 0), 11349, (11348,)),
    "banish": (TEMPLE, (0, -25, 0), 11350, (11349,)),
    "seal": (TEMPLE, (0, -31, 8), 11352, (11351,)),
}
GROUND = (-2, -17, 0)
GROUND_RECEIPT = "misty-isle-relics:5474:ground"
GROUND_FACTS = {"quest_id": TEMPLE_QUEST, "object_id": 35135, "position": list(GROUND)}
SURVEY = {
    TEMPLE: ((-6, -24, 0), 35134, 11338),
    DIG: ((-1, -21, 0), 35153, 11339),
}
_GUIDANCE = (
    "At the temple, use !relics report, contact, challenge, question or banish when ready. "
    "After the spirit is heard, use !relics ground beside the sword and !relics seal beside the altar. "
    "Use !relics inspect beside a site of interest to record a separate observation."
)


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    """Require an explicit request at its exact selected-owner floor position."""
    parts = text.lower().split()
    map_id = character["map_id"]
    if not loaded or blocked or character["instance_id"] != 0 or map_id not in SURVEY:
        raise ValueError("Visit the temple or the northern dig to examine relics.")
    if parts == [COMMAND]:
        return [], [_GUIDANCE]
    if len(parts) != 2 or parts[0] != COMMAND:
        raise ValueError(_GUIDANCE)
    action = parts[1]
    if action == "inspect":
        point, reference, objective = SURVEY[map_id]
        required = ()
        quest = HIDDEN_QUEST
        action_map = map_id
    elif action == "ground":
        action_map, point, objective, required = TEMPLE, GROUND, 11352, (11351,)
        reference = 35135
        quest = TEMPLE_QUEST
    elif action in STEPS:
        action_map, point, objective, required = STEPS[action]
        reference = objective
        quest = TEMPLE_QUEST
    else:
        raise ValueError(_GUIDANCE)

    if map_id != action_map or tuple(character[k] for k in "xyz") != point:
        raise ValueError("Stand beside the appropriate relic or report location.")
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if owner is None or any(
            owner[key] != character[key]
            for key in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError("Your position changed before the relic action.")
        before = storage.load_locked(db, owner["id"])
        if quest in before["completed"] or objective in before["objectives"]:
            return [], ["That action is already recorded."]
        if not set(required) <= set(before["objectives"]) or (
            quest == TEMPLE_QUEST and quest not in before["running"]
        ):
            raise ValueError("Complete the previous temple steps first.")
        _idle(db, owner["id"], store.now())
        if action == "ground":
            storage.record_event(db, owner["id"], GROUND_RECEIPT, GROUND_FACTS)
            return [], ["Sword grounded. Go to the altar and use !relics seal."]
        if action == "seal":
            grounding = db.execute(
                "SELECT payload FROM character_achievement_events "
                "WHERE character_id=%s AND event_key=%s",
                (owner["id"], GROUND_RECEIPT),
            ).fetchone()
            if grounding is None or grounding["payload"] != GROUND_FACTS:
                raise ValueError("Ground the sword before sealing the altar.")
        token = f"misty-isle-relics:{quest}:{objective}"
        packets = mission_toolkit.settle(
            db, store, owner, token, "generic_action_completed", reference
        )
        after = storage.load_locked(db, owner["id"])
        if objective not in after["objectives"] or (
            action == "seal" and TEMPLE_QUEST not in after["completed"]
        ):
            raise ValueError("The relic action is not available for this character.")
        if not storage.record_event(
            db,
            owner["id"],
            token,
            dict(
                quest_id=quest,
                objective_id=objective,
                action=action,
                source=reference,
                map_id=map_id,
                position=list(point),
            ),
        ):
            raise ValueError("The relic action was already registered.")
        if quest == HIDDEN_QUEST and quest in after["completed"]:
            return packets, ["The two observations identify a lost journal."]
        if action == "seal":
            return packets, ["The sword and spirit can no longer sustain the relic."]
    return packets, ["Relic action recorded."]
