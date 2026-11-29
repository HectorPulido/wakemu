"""Owner-qualified archive checks on the installed Misty Isle console."""

from functools import lru_cache
from hashlib import sha256

from wakfu_server import world_static
from wakfu_server.achievements import lifecycle, mission_toolkit, storage
from wakfu_server.combat_inventory_date_conditions import complete_owned_item_quantity
from wakfu_server.simple_item_actions import _idle

COMMAND = "!supplies archive"
MAP, CONSOLE, EFFECT = 1407, 35165, 3538
QUEST, KEY = 5463, 32341
APPROACH = (-14, -4, 0)
SOURCE_SHA = "ec9e635f766f4e231aeb3b8dc83323860e1c3643690fd2b8817457d223e6b62c"
CHECKS = {
    "ascending": (11224, "Earliest entries indexed."),
    "descending": (11222, "Latest entries indexed."),
    "sample": (11227, "Sample query recorded."),
    "calendar": (11225, "Date lookup checked."),
    "input": (11226, "Input panel checked."),
    "region": (11229, "Regional index checked."),
    "signature": (11228, "Signature query recorded."),
    "review": (11223, "Review note saved."),
}


@lru_cache(maxsize=1)
def _verify_source():
    source = next(
        (row for row in world_static.objects(MAP) if row["id"] == CONSOLE), None
    )
    if (
        source is None
        or source["type"] != "GenericActivableInteractiveElement"
        or sha256(bytes.fromhex(source["payload_hex"])).hexdigest() != SOURCE_SHA
    ):
        raise ValueError("The archive console source is unavailable.")


def _at_console(character):
    return (
        character is not None
        and (character["map_id"], character["instance_id"]) == (MAP, 0)
        and tuple(character[axis] for axis in "xyz") == APPROACH
    )


def _check_access(owner, journal, now_ms):
    if (
        owner["level"] < 230
        or not lifecycle.active_status(journal, 5334, now_ms=now_ms, strict=True)
        or 11213 not in journal["objectives"]
        or 5462 not in journal["completed"]
        or complete_owned_item_quantity(owner, (KEY,)) < 1
    ):
        raise ValueError(
            "The archive audit requires level 230, the laboratory report and its data key."
        )


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    words = text.lower().split()
    if words[:2] != COMMAND.split() or len(words) not in (2, 3):
        raise ValueError(f"Use {COMMAND} to list available checks.")
    operation = words[2] if len(words) == 3 else None
    if operation is not None and operation not in CHECKS:
        raise ValueError(f"Use {COMMAND} to list available checks.")
    hint = "Stand next to the archive console at (-14, -4) in the laboratory."
    if not loaded or blocked or not _at_console(character):
        raise ValueError(hint)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if not _at_console(owner):
            raise ValueError(hint)
        _verify_source()
        journal = storage.load_locked(db, owner["id"])
        _check_access(owner, journal, int(store.now().timestamp() * 1000))
        if QUEST in journal["completed"]:
            return [], ["The archive audit is complete."]
        if operation is None:
            pending = [
                name
                for name, (objective, _) in CHECKS.items()
                if objective not in journal["objectives"]
            ]
            return [], [
                f"Archive checks remaining: {', '.join(pending)}. Use {COMMAND} <check>."
            ]
        objective, confirmation = CHECKS[operation]
        if objective in journal["objectives"]:
            return [], ["That check was already recorded."]
        _idle(db, owner["id"], store.now())
        packets = []
        if QUEST not in journal["running"]:
            packets.extend(
                mission_toolkit.settle(
                    db,
                    store,
                    owner,
                    "misty-isle-archive-audit:admit",
                    "generic_action_completed",
                    QUEST,
                )
            )
        token = f"misty-isle-archive-audit:{objective}"
        packets.extend(
            mission_toolkit.settle(
                db, store, owner, token, "generic_action_completed", objective
            )
        )
        after = storage.load_locked(db, owner["id"])
        if objective not in after["objectives"] or not storage.record_event(
            db,
            owner["id"],
            token,
            {
                "quest_id": QUEST,
                "objective_id": objective,
                "action": operation,
                "map_id": MAP,
                "object_id": CONSOLE,
                "native_source_effect": EFFECT,
            },
        ):
            raise ValueError("The archive could not record that check.")
        if QUEST in after["completed"]:
            return packets, [confirmation, "The archive audit is complete."]
        return packets, [confirmation]
