"""Owner-scoped supply deposits and expedition handoff at headquarters."""

from wakfu_server.achievements import mission_toolkit, storage


COMMAND = "!supplies"
QUEST = 5332
MAP = 1423
ARRIVAL = (0, 0, 0)
DELIVERIES = {
    "1": (11246, ((21654, 5, "Refined Plank"), (5409, 30, "Citronana"))),
    "2": (11247, ((21048, 5, "Mystical Leather"), (20659, 10, "Coarse Fiber"))),
    "3": (11248, ((29030, 20, "Infernal Tiramisoup"),)),
}
ALL_SUPPLIES = (11246, 11247, 11248)
FINALE = {
    "report": (
        11249,
        ALL_SUPPLIES,
        "Use !supplies report to file the three received supply lists.",
        "Supply report filed. Review the expedition plan with !supplies review.",
    ),
    "review": (
        11250,
        (11249,),
        "Use !supplies review to review the expedition plan.",
        "Plan reviewed. The supplies are accounted for and ready for dispatch. "
        "Use !supplies close to hand over the reviewed report.",
    ),
    "close": (
        11251,
        (11250,),
        "Use !supplies close to hand over the reviewed report.",
        "Expedition handoff complete. Headquarters has accepted the report.",
    ),
}


def _order(text):
    parts = text.lower().split()
    if parts == [COMMAND]:
        return None
    if len(parts) == 2 and parts[0] == COMMAND and parts[1] in FINALE:
        return parts[1]
    if len(parts) == 3 and parts[:2] == [COMMAND, "deliver"] and parts[2] in DELIVERIES:
        return parts[2]
    raise ValueError("Use !supplies to see what you can do at headquarters.")


def _available(character):
    return (
        character is not None
        and character["map_id"] == MAP
        and character["instance_id"] == 0
        and character["z"] == ARRIVAL[2]
        and abs(character["x"] - ARRIVAL[0]) + abs(character["y"] - ARRIVAL[1]) <= 2
    )


def _listing(objectives):
    if set(ALL_SUPPLIES) <= set(objectives):
        for objective, _, instruction, _ in FINALE.values():
            if objective not in objectives:
                return [instruction]
    lines = ["Use !supplies deliver 1, 2 or 3 to hand in that supply list."]
    for number, (objective, items) in DELIVERIES.items():
        status = " (delivered)" if objective in objectives else ""
        summary = " + ".join(f"{quantity} x {name}" for _, quantity, name in items)
        lines.append(f"{number}. {summary}{status}")
    return lines


def _settle(db, store, character, objective, facts):
    character_id = character["id"]
    token = f"misty-isle-supplies:{objective}"
    packets = mission_toolkit.settle(
        db, store, character, token, "generic_action_completed", objective
    )
    after = storage.load_locked(db, character_id)
    if objective not in after["objectives"] or (
        objective == 11251 and QUEST not in after["completed"]
    ):
        raise ValueError("The supplies desk cannot register that action.")
    if not storage.record_event(
        db,
        character_id,
        token,
        {"quest_id": QUEST, "objective_id": objective, "map_id": MAP, **facts},
    ):
        raise ValueError("The supplies desk has already registered that action.")
    return packets


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    """Read the desk instructions or settle one explicit headquarters action."""
    from wakfu_server.native_generic_rewards import _payment
    from wakfu_server.simple_item_actions import _idle

    order = _order(text)
    if not loaded or blocked or not _available(character):
        raise ValueError("Visit the supplies desk just inside headquarters to do that.")
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        current = store.character(account_id, character["id"], db)
        if not _available(current) or any(
            current[key] != character[key]
            for key in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError(
                "Visit the supplies desk just inside headquarters to do that."
            )
        journal = storage.load_locked(db, current["id"])
        objectives = journal["objectives"]
        if QUEST in journal.get("completed", ()):
            return [], ["The expedition handoff is already complete."]
        if QUEST not in journal["running"] or 11244 not in objectives:
            raise ValueError("The supplies desk has no assignment for you.")
        if 11245 not in objectives:
            return [], [
                "Use /read here to review the headquarters supply instructions."
            ]
        if order is None:
            return [], _listing(objectives)
        if order in FINALE:
            objective, required, _, message = FINALE[order]
            if objective in objectives:
                return [], _listing(objectives)
            if not set(required) <= set(objectives):
                raise ValueError("Complete the current headquarters assignment first.")
            _idle(db, current["id"], store.now())
            packets = _settle(
                db,
                store,
                current,
                objective,
                {"action": order, "completed_prerequisites": list(required)},
            )
            return packets, [message]

        objective, items = DELIVERIES[order]
        if objective in objectives:
            return [], [f"Supply list {order} has already been delivered."]

        _idle(db, current["id"], store.now())
        packets = []
        debits = []
        for reference, quantity, _ in items:
            current, changes, consumed = _payment(
                db, store, current, {"group_cod": reference, "group_coe": quantity}
            )
            packets.extend(changes)
            if sum(row["consumed"] for row in consumed) != quantity:
                raise ValueError("The full supply list could not be delivered.")
            debits.append({"reference": reference, "quantity": quantity})

        packets.extend(_settle(db, store, current, objective, {"items": debits}))
    return packets, [f"Supply list {order} delivered."]
