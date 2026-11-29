"""Original local Savanna research interactions in the installed Zurikat hut."""

from wakfu_server import quest_inventory
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle

COMMAND = "!supplies savanna research"
QUEST = 5342
MAP = 1420
MATERIALS, DRAWING, BRIEFING, VICTORY, REPORT = 11273, 11274, 11275, 11276, 11277
ORB = 32422
DESK = (0, -2, 0)
EXAMINATION = (0, -3, 2)
SUPPLIES = ((31772, 10), (31773, 1), (31830, 10))
ORDERS = {
    "deliver": (MATERIALS, None, DESK),
    "inspect": (DRAWING, MATERIALS, EXAMINATION),
    "brief": (BRIEFING, DRAWING, DESK),
    "report": (REPORT, VICTORY, DESK),
}


def _position(character):
    return tuple(character[axis] for axis in "xyz")


def _at_station(character):
    return (
        character is not None
        and (character["map_id"], character["instance_id"]) == (MAP, 0)
        and _position(character) in {DESK, EXAMINATION}
    )


def _hint(objectives):
    if MATERIALS not in objectives:
        return f"Bring 10 Celestial Flakes, 1 Vesperal Tusk, and 10 Astracacia to the desk. Use {COMMAND} deliver."
    if DRAWING not in objectives:
        return f"Inspect the notes at (0, -3) with {COMMAND} inspect."
    if BRIEFING not in objectives:
        return f"Use {COMMAND} brief at the desk to discuss what you found."
    if VICTORY not in objectives:
        return "Defeat Timo the Possessed in the Starvannah Dungeon."
    return f"Return to the hut and use {COMMAND} report."


def _deliver(db, store, owner):
    if any(
        complete_owned_item_quantity(owner, (reference,)) < quantity
        for reference, quantity in SUPPLIES
    ):
        raise ValueError(
            "Bring 10 Celestial Flakes, 1 Vesperal Tusk, and 10 Astracacia."
        )
    packets, debits = [], []
    for reference, quantity in SUPPLIES:
        owner, changes, consumed = _payment(
            db, store, owner, {"group_cod": reference, "group_coe": quantity}
        )
        if sum(row["consumed"] for row in consumed) != quantity:
            raise ValueError("The expedition could not receive the full material list.")
        packets.extend(changes)
        debits.extend(consumed)
    return owner, packets, debits


def _settle(db, store, owner, order, objective, consumed):
    actor_id = owner["id"]
    token = f"misty-isle-savanna-research:{objective}"
    packets = mission_toolkit.settle(
        db, store, owner, token, "generic_action_completed", objective
    )
    after = storage.load_locked(db, actor_id)
    facts = {
        "quest_id": QUEST,
        "objective_id": objective,
        "action": order,
        "map_id": MAP,
        "position": list(_position(owner)),
    }
    if consumed:
        facts["consumed"] = consumed
    if (
        objective not in after["objectives"]
        or objective == REPORT
        and QUEST not in after["completed"]
        or not storage.record_event(db, actor_id, token, facts)
    ):
        raise ValueError("The expedition could not record that research step.")
    if objective == REPORT and quest_inventory.quantity(owner, [ORB]) == 0:
        packets.append(quest_inventory.grant(db, actor_id, ORB, 1)["quest_packet"])
    return packets


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    fields, prefix = text.lower().split(), COMMAND.split()
    if fields == prefix:
        order = None
    elif len(fields) == 4 and fields[:3] == prefix and fields[3] in ORDERS:
        order = fields[3]
    else:
        raise ValueError(f"Use {COMMAND} to see the current research request.")

    outside = (
        "Stand at the desk inside the Zurikat hut or beside the nearby research notes."
    )
    if not loaded or blocked or not _at_station(character):
        raise ValueError(outside)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _at_station(owner) or _position(owner) != _position(character):
            raise ValueError(outside)
        journal = storage.load_locked(db, owner["id"])
        objectives = set(journal["objectives"])
        if QUEST in journal["completed"]:
            return [], ["The Savanna research report has already been received."]
        if QUEST not in journal["running"]:
            raise ValueError(
                "Report to Jenry in the Crypt before beginning the hut research."
            )
        if order is None or ORDERS[order][0] in objectives:
            return [], [_hint(objectives)]
        objective, required, position = ORDERS[order]
        if _position(owner) != position:
            raise ValueError(
                "Stand at the research notes to inspect them, or at the desk for other requests."
            )
        if required is not None and required not in objectives:
            raise ValueError(_hint(objectives))
        _idle(db, owner["id"], store.now())
        packets, debits = [], []
        if order == "deliver":
            owner, packets, debits = _deliver(db, store, owner)
        packets.extend(_settle(db, store, owner, order, objective, debits))
        message = (
            "Research report accepted. Take the artifact to the Savanna generator."
            if order == "report"
            else _hint(objectives | {objective})
        )
        return packets, [message]
