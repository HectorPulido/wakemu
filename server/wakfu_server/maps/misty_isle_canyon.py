"""Local supply hand-in and reports for the Canyon expedition."""

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle


MAP, QUEST, PREDECESSOR = 1401, 5343, 5332
DIG_MAP = 1421
CHECK_IN, INSPECTION, DIG_REPORT, EXCAVATION, CLOSE = 11303, 11304, 11340, 11305, 11306
WORK_AREA = frozenset(
    {(-126, -100, 12), (-125, -101, 12), (-125, -99, 12), (-124, -100, 12)}
)
DIG_AREA = frozenset({(-1, -21, 0), (1, -18, 0)})
REPORT_AREAS = {MAP: WORK_AREA, DIG_MAP: DIG_AREA}
DELIVERIES = {
    "1": (11062, 31819, 25, "Zircomets"),
    "2": (11074, 31766, 10, "Primal Skins"),
    "3": (11075, 31824, 15, "Primaniola"),
    "4": (11076, 31827, 15, "Rozen"),
}
ALL_DELIVERIES = frozenset(row[0] for row in DELIVERIES.values())


def _order(text):
    parts = text.lower().split()
    if parts == ["!supplies"]:
        return None
    if (
        len(parts) == 2
        and parts[0] == "!supplies"
        and parts[1] in ("start", "report", "close")
    ):
        return parts[1]
    if (
        len(parts) == 3
        and parts[:2] == ["!supplies", "deliver"]
        and parts[2] in DELIVERIES
    ):
        return parts[2]
    raise ValueError("Use !supplies to see the Canyon camp's requests.")


def _at_desk(character):
    return (
        character is not None
        and character["instance_id"] == 0
        and tuple(character[key] for key in "xyz")
        in REPORT_AREAS.get(character["map_id"], ())
    )


def _listing(objectives):
    if EXCAVATION in objectives:
        return ["Use !supplies close at the camp to turn in the excavation report."]
    if INSPECTION in objectives:
        return [
            "File the inspection beside a marker inside the northern dig with !supplies report."
        ]
    if CHECK_IN in objectives:
        return ["Inspect one of the stone markers inside the northern dig."]
    if ALL_DELIVERIES <= objectives:
        return ["Use !supplies report to file the materials with the camp."]
    lines = ["Use !supplies deliver followed by the number of the material list."]
    for number, (objective, _, quantity, name) in DELIVERIES.items():
        status = " (received)" if objective in objectives else ""
        lines.append(f"{number}. {quantity} x {name}{status}")
    return lines


def _settle(db, store, owner, event, facts):
    actor_id = owner["id"]
    token = f"misty-isle-canyon:{event}"
    packets = mission_toolkit.settle(
        db, store, owner, token, "generic_action_completed", event
    )
    journal = storage.load_locked(db, actor_id)
    recorded = (
        QUEST in journal["running"]
        if event == QUEST
        else event in journal["objectives"]
    )
    if (
        not recorded or event == CLOSE and QUEST not in journal["completed"]
    ) or not storage.record_event(
        db, actor_id, token, {"quest_id": QUEST, "map_id": owner["map_id"], **facts}
    ):
        raise ValueError("The Canyon camp could not record this step.")
    return packets


def _dig_report(db, store, owner, order, objectives):
    if order not in (None, "report"):
        raise ValueError("Use !supplies at this marker to see which step is next.")
    if INSPECTION not in objectives:
        return [], ["Inspect a stone marker before filing the inspection."]
    if EXCAVATION in objectives:
        return [], ["Return to the camp and use !supplies close."]
    instruction = (
        "Use the good pick on the northern stone marker. The work takes five seconds."
    )
    if DIG_REPORT in objectives:
        return [], [instruction]
    if order is None:
        return [], ["Use !supplies report beside the marker to file the inspection."]
    _idle(db, owner["id"], store.now())
    packets = _settle(
        db,
        store,
        owner,
        DIG_REPORT,
        {"action": "dig-report", "objective_id": DIG_REPORT},
    )
    return packets, [instruction]


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    """Apply one explicit expedition action with the selected owner."""
    order = _order(text)
    outside_desk = (
        "Stand by the Canyon camp supply desk or a northern dig marker to do that."
    )
    if not loaded or blocked or not _at_desk(character):
        raise ValueError(outside_desk)

    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _at_desk(owner) or any(
            owner[key] != character[key]
            for key in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError(outside_desk)
        journal = storage.load_locked(db, owner["id"])
        objectives = set(journal["objectives"])
        if QUEST in journal["completed"]:
            return [], ["The Canyon camp has already accepted the excavation report."]
        if owner["map_id"] == DIG_MAP:
            if QUEST not in journal["running"]:
                raise ValueError("Join the expedition at the Canyon camp first.")
            return _dig_report(db, store, owner, order, objectives)
        if QUEST not in journal["running"]:
            if PREDECESSOR not in journal["completed"] or owner["level"] < 230:
                raise ValueError(
                    "Finish the headquarters assignment and reach level 230 first."
                )
            if order != "start":
                return [], ["Use !supplies start to join the Canyon expedition."]
            _idle(db, owner["id"], store.now())
            packets = _settle(db, store, owner, QUEST, {"action": "start"})
            return packets, _listing(objectives)
        if order in (None, "start"):
            return [], _listing(objectives)
        if order == "close":
            if EXCAVATION not in objectives:
                raise ValueError("Finish the excavation before turning in the report.")
            _idle(db, owner["id"], store.now())
            packets = _settle(
                db, store, owner, CLOSE, {"action": "close", "objective_id": CLOSE}
            )
            return packets, ["Excavation report accepted."]
        if order == "report":
            if not ALL_DELIVERIES <= objectives:
                raise ValueError(
                    "Hand in all four material lists before filing the report."
                )
            if CHECK_IN in objectives:
                return [], _listing(objectives)
            _idle(db, owner["id"], store.now())
            packets = _settle(
                db,
                store,
                owner,
                CHECK_IN,
                {"action": "report", "objective_id": CHECK_IN},
            )
            return packets, [
                "Materials recorded. Inspect a stone marker inside the northern dig."
            ]

        objective, reference, quantity, name = DELIVERIES[order]
        if objective in objectives:
            return [], [f"The camp has already received the {name}."]
        _idle(db, owner["id"], store.now())
        owner, packets, debits = _payment(
            db, store, owner, {"group_cod": reference, "group_coe": quantity}
        )
        if sum(row["consumed"] for row in debits) != quantity:
            raise ValueError("The full material list could not be delivered.")
        packets.extend(
            _settle(
                db,
                store,
                owner,
                objective,
                {
                    "action": "deliver",
                    "objective_id": objective,
                    "item": reference,
                    "quantity": quantity,
                },
            )
        )
        return packets, [f"The camp received {quantity} x {name}."]
