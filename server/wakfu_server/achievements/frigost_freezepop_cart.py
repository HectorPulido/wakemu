"""Restore the exact native cart's note and workshop key."""

from psycopg.types.json import Jsonb

CART = (507, 18141, 0, 0, 1220, 2181, 15986, 1)
CART_STOCK = ((290, 2291, 16066), (291, 2292, 15984))
KEY_REFERENCE = 15984
NOTE_REFERENCE = 16066
RECEIPT = {
    "kind": "configured_quest_interactive_v1",
    "map_id": 507,
    "object_id": 18141,
    "action_id": 0,
    "parameter": 0,
    "quest_id": 1220,
    "objective_id": 2181,
}


def matches(rule):
    return (
        tuple(
            rule.get(key)
            for key in (
                "map_id",
                "object_id",
                "action_id",
                "parameter",
                "quest_id",
                "objective_id",
                "required_item",
                "required_quantity",
            )
        )
        == CART
    )


def _stock(db):
    from wakfu_server import native_generic_rewards

    program = native_generic_rewards._rule(db, CART[0], CART[1])
    if program is None:
        return None
    effects = [item for item in program["effects"] if item["effect_type"] == 4]
    if (
        (
            program["descriptor_id"],
            program["native_action_id"],
            program["wire_action"],
            program["group_id"],
            program["group_cod"],
            program["group_coe"],
        )
        != (120, 127, 0, 128, 15986, 1)
        or program["action_criterion"] != "IsAchievementRunning(1220)"
        or len(effects) != len(CART_STOCK)
    ):
        raise ValueError("Unqualified original Freezepop cart program")
    result = {}
    for effect, (effect_id, table, reference) in zip(effects, CART_STOCK, strict=True):
        if (effect["effect_reference"], effect["loot_list_id"]) != (
            effect_id,
            table,
        ) or effect["criterion"] != "IsAchievementRunning(1220)":
            raise ValueError("Original Freezepop cart stock changed")
        products = native_generic_rewards._products(
            db, effect, allowed=lambda criterion: not criterion
        )
        if products != {reference: 1}:
            raise ValueError("Original Freezepop cart requires one deterministic item")
        result.update(products)
    return result


def _has_key(character):
    from wakfu_server import quest_inventory

    return quest_inventory.quantity(character, (KEY_REFERENCE,)) > 0


def completed_cart(db, store, character):
    """Grant the two reviewed products after the existing payment succeeds."""
    from . import rewards

    stock = _stock(db)
    if stock is None:
        return []
    packets = []
    if not db.execute(
        "SELECT 1 FROM inventory_items WHERE character_id=%s AND reference=%s LIMIT 1",
        (character["id"], NOTE_REFERENCE),
    ).fetchone():
        packets.extend(
            rewards._item(db, store, character, NOTE_REFERENCE, stock[NOTE_REFERENCE])
        )
    if not _has_key(character):
        packets.extend(
            rewards._item(db, store, character, KEY_REFERENCE, stock[KEY_REFERENCE])
        )
    return packets


def recover_key(db, store, character, journal):
    """Replace a missing key for a genuine unfinished sequel after cart completion."""
    if (
        1220 not in journal["completed"]
        or 1221 not in journal["running"]
        or 2181 not in journal["objectives"]
        or _has_key(character)
    ):
        return []
    if (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s "
            "AND event_key='quest-interactive:1220:2181' AND payload @> %s",
            (character["id"], Jsonb(RECEIPT)),
        ).fetchone()
        is None
    ):
        return []
    stock = _stock(db)
    if stock is None:
        return []
    from . import rewards

    return rewards._item(db, store, character, KEY_REFERENCE, stock[KEY_REFERENCE])
