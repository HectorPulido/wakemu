"""Seed supply and recovery for Rii's ecosystem lesson.

This is a local recovery policy, not a recovered original NPC reward. The
caller starts quest 5155 in the same owned-character transaction; planting and
harvesting still use their ordinary native mechanics.
"""

from . import rewards, storage


def can_recover_from_cut(db, character, resource, rule):
    """Return a seed on any destructive cut of the student's unseeded flower."""
    if (
        (character["map_id"], character["instance_id"]) != (1385, 0)
        or (resource["map_id"], resource["instance_id"]) != (1385, 0)
        or resource["resource_reference"] != 825
        or (resource["stage"], rule["action_id"])
        not in ((2, 2268), (3, 2270), (4, 2271))
        or rule["item_reference"] != 31006
        or rule["raw_getters"]["cvF"] != 0
    ):
        return False
    state = storage.load_locked(db, character["id"])
    if (
        5155 not in state["running"]
        or 10598 in state["objectives"]
        or state["variables"].get("759", 0) >= 3
    ):
        return False
    return (
        db.execute(
            "SELECT 1 FROM planting_receipts p WHERE p.resource_uid=%s "
            "AND p.character_id=%s AND p.success "
            "AND NOT EXISTS (SELECT 1 FROM resource_harvest_receipts h "
            "WHERE h.resource_uid=p.resource_uid AND h.character_id=p.character_id "
            "AND h.action_id=2269)",
            (resource["resource_uid"], character["id"]),
        ).fetchone()
        is not None
    )


def recover_if_stranded(db, store, character):
    """Replace one lost seed, once per planting history, without quest credit.

    The caller owns the account and selected character locks. A consumed seed
    can fail to take root or another player can remove the last planted flower.
    Reopening the conversation or logging in again cannot mint another seed.
    """
    if (character.get("map_id"), character.get("instance_id")) != (1385, 0):
        return []
    owner = character["id"]
    state = storage.load_locked(db, owner)
    if 5155 not in state["running"] or {10598, 10599, 10600}.issubset(
        state["objectives"]
    ):
        return []
    if db.execute(
        "SELECT 1 FROM inventory_items WHERE character_id=%s AND reference=31007 "
        "AND quantity>0 LIMIT 1",
        (owner,),
    ).fetchone():
        return []
    supply = db.execute(
        "SELECT count(*) AS attempts, count(r.resource_uid) AS growing "
        "FROM planting_receipts p LEFT JOIN planted_resources r "
        "ON p.success AND r.resource_uid=p.resource_uid AND r.map_id=1385 "
        "AND r.instance_id=0 AND r.resource_reference=825 "
        "WHERE p.character_id=%s AND p.request->>'action_id'='13500'",
        (owner,),
    ).fetchone()
    if supply["growing"]:
        return []
    from wakfu_server.ecology_feedback import information

    try:
        # Roll the receipt back with the item if there is no free slot.
        with db.transaction():
            if not storage.record_event(
                db,
                owner,
                f"rii-flower-rescue:5155:{supply['attempts']}",
                dict(
                    kind="rii_flower_rescue", quest_id=5155, reference=31007, quantity=1
                ),
            ):
                return []
            packets = rewards._item(db, store, character, 31007, 1)
    except rewards.RewardCapacity:
        return [
            information(
                "Free a bag slot and talk to Kheperalia for a replacement seed."
            )
        ]
    return [
        *packets,
        information(
            "Kheperalia replaced your last seed. Plant it and gather seeds before cutting the flower."
        ),
    ]


def grant_if_missing(db, store, character):
    """Bring the student's supply up to three seeds on initial acceptance."""
    from wakfu_server.planting import SEEDS

    seed = SEEDS.get(31007)
    if not seed or seed.get("resource_reference") != 825:
        raise ValueError("Celestial flower seed differs from native catalog")
    prior = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character["id"], "rii-starter-flower-seed:5155"),
    ).fetchone()
    if prior is not None:
        payload = prior["payload"]
        if (
            not isinstance(payload, dict)
            or payload.get("kind") != "reconstructed_rii_starter_seed"
            or payload.get("quest_id") != 5155
            or payload.get("reference") != 31007
            or type(payload.get("quantity")) is not int
            or not 1 <= payload["quantity"] <= 3
        ):
            raise ValueError("Invalid Rii starter seed receipt")
        # The original delivery owns its quantity. Inventory may legitimately
        # shrink after planting; recomputing it would conflict with that receipt.
        return []
    rows = db.execute(
        "SELECT quantity FROM inventory_items WHERE character_id=%s AND reference=%s "
        "AND quantity>0 FOR UPDATE",
        (character["id"], 31007),
    ).fetchall()
    quantity = max(0, 3 - sum(row["quantity"] for row in rows))
    if not quantity:
        return []
    if not storage.record_event(
        db,
        character["id"],
        "rii-starter-flower-seed:5155",
        {
            "kind": "reconstructed_rii_starter_seed",
            "quest_id": 5155,
            "reference": 31007,
            "quantity": quantity,
        },
    ):
        return []
    return rewards._item(db, store, character, 31007, quantity)


def refresh_after_delivery(store, account_id, character, packets):
    """Refresh only the current owned character after inventory publication."""
    if not any(opcode in (12470, 12471) for opcode, _ in packets):
        return character
    from wakfu_server.inventory_move import reload_inventory

    return reload_inventory(store, account_id, character)
