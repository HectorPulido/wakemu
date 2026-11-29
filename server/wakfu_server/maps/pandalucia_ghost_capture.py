"""Authored physical reward for the installed Pandalucia capture callback."""

import re
import struct

from wakfu_server.achievements import storage

MAP = 1252
OBJECT = 32118
DESCRIPTOR = 1421
EFFECT = 3222
QUEST = 4673
PAYMENT_OBJECTIVE = 9663
CAPTURE_OBJECTIVE = 9664
ESSENCE = 27061
DURATION_MS = 5000
APPROACH = (61, -232, -72)
BODY = struct.pack(">qHH", OBJECT, 0, 0)
CRITERION = (
    "IsAchievementRunning(4673)\r\n"
    "and IsAchievementObjectiveComplete(9663)\r\n"
    "and not IsAchievementObjectiveComplete(9664)"
)
PAYMENT = [
    {"item_reference": 24029, "quantity": 500},
    {"item_reference": 27050, "quantity": 30},
    {"item_reference": 27051, "quantity": 5},
]


def is_source(map_id, object_id):
    return (map_id, object_id) == (MAP, OBJECT)


def is_callback(map_id, object_id, effect_reference, parameters):
    return (
        is_source(map_id, object_id) and effect_reference == EFFECT and parameters == []
    )


def _event(db, character_id, key):
    row = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character_id, key),
    ).fetchone()
    return None if row is None else row["payload"]


def _validate_rule(rule):
    expected = {
        "map_id": MAP,
        "object_id": OBJECT,
        "descriptor_id": DESCRIPTOR,
        "group_id": 1723,
        "native_action_id": 1773,
        "wire_action": 0,
        "group_cog": DURATION_MS,
        "group_cod": 0,
        "group_coe": 0,
        "group_cof": False,
        "x": 62,
        "y": -232,
        "z": -72,
        "action_criterion": "",
        "lifecycle_mode": "ONCE_PER_CHARACTER_RECONSTRUCTED",
        "approaches": [list(APPROACH)],
    }
    effects = rule.get("effects", [])
    effect = {
        "effect_reference": EFFECT,
        "effect_type": 1,
        "criterion": CRITERION,
        "parameters": [],
        "item_reference": None,
        "item_quantity": None,
        "loot_list_id": None,
    }
    if (
        any(rule.get(key) != value for key, value in expected.items())
        or len(effects) != 1
        or any(effects[0].get(key) != value for key, value in effect.items())
    ):
        raise ValueError("Ghost capture differs from its installed ritual source")


def products(db, character, rule, ticket, *, generation):
    """Return one essence after generic finish has settled under the owner lock.

    The caller owns the loaded session, lease, elapsed-time check and inventory
    transaction. This callback checks both durable occupation receipts before
    producing the authored reward through the ordinary generic item path.
    """
    from wakfu_server import native_generic_rewards

    _validate_rule(rule)
    position = [character[key] for key in ("map_id", "instance_id", "x", "y", "z")]
    if position != [MAP, 0, *APPROACH]:
        raise ValueError("Ghost capture requires the original public approach")
    expected = native_generic_rewards._operation_identity(
        rule, character, character["account_id"], generation, BODY
    )
    token = ticket.get("token") if isinstance(ticket, dict) else None
    if (
        type(token) is not str
        or re.fullmatch(r"[0-9a-f]{32}", token) is None
        or type(ticket.get("due_ms")) is not int
        or ticket != dict(expected, token=token, due_ms=ticket["due_ms"])
        or _event(db, character["id"], "native-generic-reward-start:" + token) != ticket
        or _event(db, character["id"], "native-generic-reward-finish:" + token)
        != expected
    ):
        raise ValueError("Ghost capture requires its completed owner occupation")
    state = storage.load_locked(db, character["id"])
    if (
        QUEST not in state["running"]
        or PAYMENT_OBJECTIVE not in state["objectives"]
        or CAPTURE_OBJECTIVE in state["objectives"]
    ):
        raise ValueError("Ghost capture requires the owner's pending paid ritual")
    payment = _event(
        db, character["id"], f"native-quest-delivery:{QUEST}:{PAYMENT_OBJECTIVE}"
    )
    expected_payment = {
        "kind": "qualified_native_quest_conversation_v1",
        "character_id": character["id"],
        "account_id": character["account_id"],
        "quest_id": QUEST,
        "objective_id": PAYMENT_OBJECTIVE,
        "reference_id": 5082,
        "action_id": 1105,
        "node_id": 4647,
        "choice_id": 11535,
        "items": PAYMENT,
    }
    if payment is None or any(
        payment.get(key) != value for key, value in expected_payment.items()
    ):
        raise ValueError(
            "Ghost capture requires the actual Lab Elfive material payment"
        )
    return {ESSENCE: 1}


def confirm_credit(db, character):
    """Keep the inventory award and its toolkit objective in one transaction."""
    if CAPTURE_OBJECTIVE not in storage.load_locked(db, character["id"])["objectives"]:
        raise ValueError("Ghost capture did not settle its configured objective")
