"""Original local interactions for the Misty Isle Savanna expedition."""

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle

COMMAND = "!supplies savanna"
QUEST = 5341
PREDECESSOR = 5332
FISH, FRUIT, FOUND, REPORT, HARVESTED = 11268, 11269, 11270, 11271, 11272
HUT_MAP, CRYPT_MAP = 1401, 1437
STATIONS = {
    HUT_MAP: frozenset({(-18, -68, 4), (-17, -68, 4)}),
    CRYPT_MAP: frozenset({(0, -5, 0), (0, -6, 0)}),
}
ORDERS = frozenset({"start", "fish", "fruit", "report"})


def _at_station(character):
    return (
        character is not None
        and character["instance_id"] == 0
        and tuple(character[axis] for axis in "xyz")
        in STATIONS.get(character["map_id"], ())
    )


def _settle(db, store, owner, event, action, consumed=()):
    actor_id = owner["id"]
    token = f"misty-isle-savanna:{event}"
    packets = mission_toolkit.settle(
        db, store, owner, token, "generic_action_completed", event
    )
    state = storage.load_locked(db, actor_id)
    valid = (
        QUEST in state["running"] if event == QUEST else event in state["objectives"]
    )
    if event == REPORT:
        valid = valid and QUEST in state["completed"]
    facts = {
        "quest_id": QUEST,
        "action": action,
        "map_id": owner["map_id"],
        "position": [owner[axis] for axis in "xyz"],
    }
    if event != QUEST:
        facts["objective_id"] = event
    if consumed:
        facts["consumed"] = consumed
    if not valid or not storage.record_event(db, actor_id, token, facts):
        raise ValueError("The Savanna assignment could not record that step.")
    return packets


def _hut_hint(objectives):
    if FISH not in objectives:
        return f"Bring one Lunafish here and use {COMMAND} fish."
    if HARVESTED not in objectives:
        return "Pick an Odd Fruit from a mature Astracacia in the Savanna."
    if FRUIT not in objectives:
        return f"Show Brossar the fruit you collected with {COMMAND} fruit."
    return "Look for Jenry in the Crypt. Its entrance opens at night."


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    fields = text.lower().split()
    if fields == COMMAND.split():
        order = None
    elif len(fields) == 3 and fields[:2] == COMMAND.split() and fields[2] in ORDERS:
        order = fields[2]
    else:
        raise ValueError(f"Use {COMMAND} for the next Savanna step.")

    outside = "Stand beside Brossar outside the hut or by the expedition station inside the Crypt."
    if not loaded or blocked or not _at_station(character):
        raise ValueError(outside)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _at_station(owner) or any(
            owner[key] != character[key]
            for key in ("map_id", "instance_id", "x", "y", "z")
        ):
            raise ValueError(outside)
        journal = storage.load_locked(db, owner["id"])
        objectives = set(journal["objectives"])
        if QUEST in journal["completed"]:
            return [], ["The Savanna report has already been received."]
        running = QUEST in journal["running"]

        if owner["map_id"] == CRYPT_MAP:
            if not running or FOUND not in objectives:
                raise ValueError("Reach the Crypt after completing Brossar's requests.")
            if order is None:
                return [], [f"Use {COMMAND} report to check in with Jenry."]
            if order != "report":
                raise ValueError(f"Use {COMMAND} report at this station.")
            _idle(db, owner["id"], store.now())
            packets = _settle(db, store, owner, REPORT, order)
            return packets, [
                "Jenry received your report. The Savanna assignment is complete."
            ]

        if not running:
            if PREDECESSOR not in journal["completed"] or owner["level"] < 230:
                raise ValueError(
                    "Finish the headquarters assignment and reach level 230 first."
                )
            if order is None:
                return [], [
                    f"Use {COMMAND} start beside the hut to take the assignment."
                ]
            if order != "start":
                raise ValueError(f"Take the assignment with {COMMAND} start first.")
            _idle(db, owner["id"], store.now())
            return _settle(db, store, owner, QUEST, order), [_hut_hint(objectives)]

        if order in (None, "start"):
            return [], [_hut_hint(objectives)]
        if order == "fish":
            if FISH in objectives:
                return [], [_hut_hint(objectives)]
            _idle(db, owner["id"], store.now())
            owner, packets, consumed = _payment(
                db, store, owner, {"group_cod": 31811, "group_coe": 1}
            )
            if sum(row["consumed"] for row in consumed) != 1:
                raise ValueError("The Lunafish could not be delivered.")
            packets.extend(_settle(db, store, owner, FISH, order, consumed))
            return packets, [_hut_hint(objectives | {FISH})]
        if order == "fruit":
            if FRUIT in objectives:
                return [], [_hut_hint(objectives)]
            if not {FISH, HARVESTED} <= objectives:
                raise ValueError(
                    "Deliver the Lunafish and collect the Odd Fruit first."
                )
            _idle(db, owner["id"], store.now())
            return _settle(db, store, owner, FRUIT, order), [
                _hut_hint(objectives | {FRUIT})
            ]
        raise ValueError("Report to Jenry inside the Crypt.")
