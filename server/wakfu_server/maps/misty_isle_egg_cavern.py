"""Original local reception and material hand-in at the Egg Cavern."""

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle


MAP, QUEST = 1436, 5339
ARRIVED, CONTACT, OBSERVED, REPORT = 11296, 11307, 11313, 11358
DUNGEON_QUEST, DUNGEON_WIN, DUNGEON_REPORT = 5340, 11299, 11300
WORK_AREA = frozenset({(-1, -9, 0), (0, -9, 0), (1, -9, 0)})
DELIVERIES = {
    "1": (11297, 31809, 30, "Sea Boss"),
    "2": (11301, 31790, 10, "Ancestral Essence"),
    "3": (11302, 31760, 10, "Primitive Scales"),
}
ALL_DELIVERIES = frozenset(row[0] for row in DELIVERIES.values())


def _order(text):
    parts = text.lower().split()
    if parts == ["!supplies"]:
        return None
    if (
        len(parts) == 2
        and parts[0] == "!supplies"
        and parts[1]
        in (
            "contact",
            "report",
            "dungeon-report",
        )
    ):
        return parts[1]
    if (
        len(parts) == 3
        and parts[:2] == ["!supplies", "deliver"]
        and parts[2] in DELIVERIES
    ):
        return parts[2]
    raise ValueError("Use !supplies to see the cavern's current requests.")


def _available(character):
    return (
        character is not None
        and (character["map_id"], character["instance_id"]) == (MAP, 0)
        and tuple(character[key] for key in "xyz") in WORK_AREA
    )


def _listing(objectives):
    if CONTACT not in objectives:
        return ["Use !supplies contact at the cavern work area to check in."]
    if OBSERVED not in objectives:
        return ["Inspect either egg before bringing the materials."]
    if ALL_DELIVERIES <= objectives:
        return ["All materials are in. Use !supplies report to close the handoff."]
    lines = ["Use !supplies deliver 1, 2 or 3 at the cavern work area."]
    for number, (objective, _, count, name) in DELIVERIES.items():
        suffix = " (received)" if objective in objectives else ""
        lines.append(f"{number}. {count} x {name}{suffix}")
    return lines


def _settle(db, store, owner, objective, facts, *, quest=QUEST, terminal=False):
    actor_id = owner["id"]
    token = f"misty-isle-egg-cavern:{objective}"
    packets = mission_toolkit.settle(
        db, store, owner, token, "generic_action_completed", objective
    )
    journal = storage.load_locked(db, actor_id)
    if objective not in journal["objectives"] or (
        terminal and quest not in journal["completed"]
    ):
        raise ValueError("The cavern crew could not record this step.")
    if not storage.record_event(
        db,
        actor_id,
        token,
        dict(quest_id=quest, objective_id=objective, map_id=MAP, **facts),
    ):
        raise ValueError("The cavern crew has already recorded this step.")
    return packets


def _dungeon_return(db, store, owner, journal, order):
    if DUNGEON_QUEST in journal["completed"]:
        return [], ["The cavern crew has already received the dungeon report."]
    if DUNGEON_QUEST not in journal["running"]:
        return [], ["The cavern handoff is complete."]
    if DUNGEON_WIN not in journal["objectives"]:
        return [], ["Defeat the Dazzlosaurus before filing the dungeon report."]
    if order != "dungeon-report":
        return [], ["Use !supplies dungeon-report to report the dungeon victory."]
    _idle(db, owner["id"], store.now())
    packets = _settle(
        db,
        store,
        owner,
        DUNGEON_REPORT,
        {"action": order, "completed_prerequisite": DUNGEON_WIN},
        quest=DUNGEON_QUEST,
        terminal=True,
    )
    from wakfu_server import misty_isle_forest_orb

    packets.extend(misty_isle_forest_orb.grant_for_report(db, owner))
    return packets, ["The cavern crew has filed your report on the Dazzlosaurus."]


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    order = _order(text)
    position_notice = "Visit the cavern work area near (0, -9) to use !supplies."
    if not loaded or blocked or not _available(character):
        raise ValueError(position_notice)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _available(owner) or any(
            owner[key] != character[key]
            for key in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError(position_notice)
        journal = storage.load_locked(db, owner["id"])
        objectives = set(journal["objectives"])
        if QUEST in journal["completed"]:
            return _dungeon_return(db, store, owner, journal, order)
        if QUEST not in journal["running"] or ARRIVED not in objectives:
            raise ValueError("The cavern crew has no assignment for you.")
        if order is None:
            return [], _listing(objectives)
        if order == "contact":
            if CONTACT in objectives:
                return [], _listing(objectives)
            _idle(db, owner["id"], store.now())
            return _settle(db, store, owner, CONTACT, {"action": order}), [
                "Checked in with the cavern crew. Inspect either egg next."
            ]
        if order == "report":
            if not ALL_DELIVERIES <= objectives:
                raise ValueError("Finish all three material hand-ins before reporting.")
            _idle(db, owner["id"], store.now())
            return _settle(
                db, store, owner, REPORT, {"action": order}, terminal=True
            ), ["The cavern crew has accepted the materials and your report."]
        if order == "dungeon-report":
            raise ValueError("Finish the cavern material handoff first.")
        if OBSERVED not in objectives:
            raise ValueError("Inspect either egg before bringing the materials.")
        objective, reference, quantity, name = DELIVERIES[order]
        if objective in objectives:
            return [], [f"The cavern crew has already received {name}."]
        _idle(db, owner["id"], store.now())
        owner, packets, consumed = _payment(
            db, store, owner, dict(group_cod=reference, group_coe=quantity)
        )
        if sum(row["consumed"] for row in consumed) != quantity:
            raise ValueError("The cavern crew needs the full requested quantity.")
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
