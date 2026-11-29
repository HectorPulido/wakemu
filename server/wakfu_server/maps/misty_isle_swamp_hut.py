"""Local material handoff at the native Bwork hut on Misty Isle."""

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.misty_isle_supplies import COMMAND
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle


MAP, QUEST = 1431, 5345
AUDIENCE, ARRIVED, REPORT = 11179, 11180, 11184
WORK_AREA = frozenset({(-2, -42, 0), (-2, -41, 0), (-2, -43, 0), (-1, -42, 0)})
DELIVERIES = {
    "1": (11181, 31789, 10, "Clan Emblem"),
    "2": (11182, 31785, 1, "Primitive Statuette"),
    "3": (11183, 31784, 10, "Carminite Gem"),
}
ALL_DELIVERIES = frozenset(row[0] for row in DELIVERIES.values())
POSITION = ("map_id", "instance_id", "x", "y", "z")
POSITION_NOTICE = "Visit the Bwork hut work area near (-2, -42) to use !supplies."


def _order(text):
    parts = text.lower().split()
    if parts == [COMMAND]:
        return None
    if parts == [COMMAND, "report"]:
        return "report"
    if len(parts) == 3 and parts[:2] == [COMMAND, "deliver"] and parts[2] in DELIVERIES:
        return parts[2]
    raise ValueError("Use !supplies to see the hut's current requests.")


def _available(owner):
    return (
        owner is not None
        and (owner["map_id"], owner["instance_id"]) == (MAP, 0)
        and tuple(owner[key] for key in "xyz") in WORK_AREA
    )


def _listing(objectives):
    if ALL_DELIVERIES <= objectives:
        return ["Use !supplies report to file the three completed deliveries."]
    lines = ["Use !supplies deliver 1, 2 or 3 to hand the listed materials to Lebbocq."]
    for number, (objective, _, quantity, name) in DELIVERIES.items():
        status = " (received)" if objective in objectives else ""
        lines.append(f"{number}. {quantity} x {name}{status}")
    return lines


def _settle(db, store, owner, objective, facts):
    token = f"misty-isle-swamp-hut:{objective}"
    packets = mission_toolkit.settle(
        db, store, owner, token, "generic_action_completed", objective
    )
    journal = storage.load_locked(db, owner["id"])
    if objective not in journal["objectives"] or (
        objective == REPORT and QUEST not in journal["completed"]
    ):
        raise ValueError("The hut could not record this handoff.")
    if not storage.record_event(
        db,
        owner["id"],
        token,
        dict(quest_id=QUEST, objective_id=objective, map_id=MAP, **facts),
    ):
        raise ValueError("The hut has already recorded this handoff.")
    return packets


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    order = _order(text)
    if not loaded or blocked or not _available(character):
        raise ValueError(POSITION_NOTICE)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _available(owner) or any(
            owner[key] != character[key] for key in POSITION
        ):
            raise ValueError(POSITION_NOTICE)
        journal = storage.load_locked(db, owner["id"])
        if QUEST in journal["completed"]:
            return [], ["Lebbocq has already filed your report."]
        objectives = set(journal["objectives"])
        if QUEST not in journal["running"] or not {AUDIENCE, ARRIVED} <= objectives:
            raise ValueError(
                "Finish the audience and enter the hut through its main door."
            )
        if order is None:
            return [], _listing(objectives)
        if order == "report":
            if not ALL_DELIVERIES <= objectives:
                raise ValueError("Finish all three material handoffs before reporting.")
            _idle(db, owner["id"], store.now())
            return _settle(
                db,
                store,
                owner,
                REPORT,
                {"action": order, "items_received": sorted(ALL_DELIVERIES)},
            ), ["Lebbocq has filed the report on the clan materials."]

        objective, reference, quantity, name = DELIVERIES[order]
        if objective in objectives:
            return [], [f"Lebbocq has already received {name}."]
        _idle(db, owner["id"], store.now())
        owner, packets, consumed = _payment(
            db, store, owner, dict(group_cod=reference, group_coe=quantity)
        )
        if sum(row["consumed"] for row in consumed) != quantity:
            raise ValueError("Lebbocq needs the full requested quantity.")
        packets.extend(
            _settle(
                db,
                store,
                owner,
                objective,
                dict(action="deliver", reference=reference, quantity=quantity),
            )
        )
        return packets, [f"Delivered {quantity} x {name}."]
