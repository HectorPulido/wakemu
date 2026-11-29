"""Explicit local expedition actions at the verified Desolation stations."""

from wakfu_server import quest_inventory
from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle

COMMAND = "!supplies desolation"
PRELUDE, PIT = 5347, 5348
ORB = 32424
ISLE, CAVERN = 1401, 1427
EXCAVATORS = (ISLE, 24, -230, 8)
REPORT_DESK = (ISLE, 17, -284, 16)
PIT_ASSISTANCE = (CAVERN, 294, 232, 0)
STATIONS = frozenset((EXCAVATORS, REPORT_DESK, PIT_ASSISTANCE))

# An explicit action is separate from discovering the station.
ORDERS = {
    "find": (PRELUDE, 11281, None, EXCAVATORS),
    "brief": (PRELUDE, 11314, 11281, EXCAVATORS),
    "report": (PRELUDE, 11283, 11282, REPORT_DESK),
    "deliver": (PRELUDE, 11284, 11283, REPORT_DESK),
    "repair-report": (PRELUDE, 11287, 11286, REPORT_DESK),
    "help": (PIT, 11289, 11288, PIT_ASSISTANCE),
    "debrief": (PIT, 11291, 11290, REPORT_DESK),
    "finish": (PIT, 11294, 11293, REPORT_DESK),
}
PROGRESS = (
    (11281, "find", "Stand outside the excavation entrance at (24,-230)."),
    (11314, "brief", "Ask the excavators what is blocking their work."),
    (11282, None, "Take the nearby excavation entrance and defeat its private group."),
    (11283, "report", "Report at the expedition station at (17,-284)."),
    (11284, "deliver", "Bring 30 Fragmonnite to the expedition station."),
    (11285, None, "Inspect the train with its original interaction."),
    (11286, None, "Use the repair action with five Ancestral Steel."),
    (11287, "repair-report", "Report the completed repair at the expedition station."),
    (11288, None, "Enter the pit at the southern dig site."),
    (11289, "help", "Ask for help at (294,232) inside the pit."),
    (
        11290,
        None,
        "Use the pit mechanism at (295,242), then the far exit at (323,257).",
    ),
    (11291, "debrief", "Discuss the pit incident at the expedition station."),
    (11292, None, "Search the factory entrance for a separate private trial."),
    (11293, None, "Defeat the private factory defender."),
    (11294, "finish", "Return to the expedition station to settle the final report."),
)


def _position(character):
    return tuple(character[key] for key in ("map_id", "x", "y", "z"))


def _in_scope(character):
    return (
        character is not None
        and character["instance_id"] == 0
        and _position(character) in STATIONS
    )


def _instruction(objectives):
    for objective, order, message in PROGRESS:
        if objective not in objectives:
            return message if order is None else f"{message} Use {COMMAND} {order}."
    return (
        "Desolation report filed. Take the resonance orb to the Desolation generator."
    )


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    parts = text.lower().split()
    if parts[:2] != COMMAND.split() or len(parts) not in (2, 3):
        raise ValueError(f"Use {COMMAND} to see the current assignment.")
    order = parts[2] if len(parts) == 3 else None
    if order not in (None, "start", *ORDERS):
        raise ValueError(f"Use {COMMAND} to see the current assignment.")
    if not loaded or blocked or not _in_scope(character):
        raise ValueError("Stand at an expedition station before making a request.")
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _in_scope(owner) or _position(owner) != _position(character):
            raise ValueError("The expedition station is out of reach.")
        journal = storage.load_locked(db, owner["id"])
        objectives = set(journal["objectives"])
        if order is None:
            if (
                PRELUDE not in journal["running"]
                and PRELUDE not in journal["completed"]
            ):
                return [], [
                    f"From the expedition station use {COMMAND} start after headquarters."
                ]
            return [], [_instruction(objectives)]
        if order == "start":
            if PRELUDE in journal["running"] or PRELUDE in journal["completed"]:
                return [], [_instruction(objectives)]
            if (
                _position(owner) != REPORT_DESK
                or owner["level"] < 230
                or 5332 not in journal["completed"]
            ):
                raise ValueError(
                    "Finish headquarters at real level 230 and visit the expedition station."
                )
            event = PRELUDE
        else:
            quest, event, previous, station = ORDERS[order]
            if event in objectives:
                return [], [_instruction(objectives)]
            if (
                quest not in journal["running"]
                or _position(owner) != station
                or previous is not None
                and previous not in objectives
            ):
                raise ValueError(_instruction(objectives))
        _idle(db, owner["id"], store.now())
        packets = []
        if order == "deliver":
            owner, changes, consumed = _payment(
                db,
                store,
                owner,
                {"group_cod": 31821, "group_coe": 30},
            )
            if sum(row["consumed"] for row in consumed) != 30:
                raise ValueError("The expedition needs the full material delivery.")
            packets.extend(changes)
        packets.extend(
            mission_toolkit.settle(
                db,
                store,
                owner,
                f"desolation-station:{event}",
                "generic_action_completed",
                event,
            )
        )
        after = storage.load_locked(db, owner["id"])
        if (
            PRELUDE not in after["running"]
            if order == "start"
            else event not in after["objectives"]
        ):
            raise ValueError("The expedition could not record this action.")
        if order == "finish":
            if PIT not in after["completed"]:
                raise ValueError("The expedition could not close the final report.")
            if quest_inventory.quantity(owner, [ORB]) == 0:
                packets.append(
                    quest_inventory.grant(db, owner["id"], ORB, 1)["quest_packet"]
                )
        return packets, [_instruction(set(after["objectives"]))]
