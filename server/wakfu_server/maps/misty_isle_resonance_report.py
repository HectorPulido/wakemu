"""The owner's explicit return to the energized Misty Isle mechanism."""

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.simple_item_actions import _idle


MAP, QUEST, OBJECTIVE = 1401, 5333, 11208
POSITION = (-38, -157, 0)
PREREQUISITES = frozenset({11267, 11203, 11204, 11205, 11206, 11207})
COMMAND = "!supplies resonance"
RECEIPT = "misty-isle-resonance-report:11208"
CONTINUE = "Milo went ahead. Follow him through the nearby passage."


def _at_mechanism(owner):
    return (
        owner is not None
        and (owner["map_id"], owner["instance_id"]) == (MAP, 0)
        and tuple(owner[axis] for axis in "xyz") == POSITION
    )


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    command = " ".join(text.lower().split())
    if command not in (COMMAND, f"{COMMAND} report"):
        raise ValueError(f"Use {COMMAND} to check the mechanism.")
    marker_hint = "Return to the mechanism at (-38, -157) on Misty Isle."
    if not loaded or blocked or not _at_mechanism(character):
        raise ValueError(marker_hint)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _at_mechanism(owner):
            raise ValueError(marker_hint)
        actor_id = owner["id"]
        journal = storage.load_locked(db, actor_id)
        if QUEST in journal["completed"]:
            return [], [CONTINUE]
        if QUEST not in journal["running"] or not PREREQUISITES <= set(
            journal["objectives"]
        ):
            raise ValueError(
                "Solve the board and activate all five resonances before checking in."
            )
        if command == COMMAND:
            return [], [f"Use {COMMAND} report to inspect the energized mechanism."]
        _idle(db, actor_id, store.now())
        packets = mission_toolkit.settle(
            db, store, owner, RECEIPT, "generic_action_completed", OBJECTIVE
        )
        after = storage.load_locked(db, actor_id)
        if OBJECTIVE not in after["objectives"] or QUEST not in after["completed"]:
            raise ValueError("The expedition could not record the check-in.")
        if not storage.record_event(
            db,
            actor_id,
            RECEIPT,
            {
                "quest_id": QUEST,
                "objective_id": OBJECTIVE,
                "map_id": MAP,
                "position": list(POSITION),
                "action": "check-in",
                "completed_prerequisites": sorted(PREREQUISITES),
            },
        ):
            raise ValueError("The expedition has already recorded this check-in.")
        return packets, [CONTINUE]
