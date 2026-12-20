"""Deliver committed HTTP shop purchases to the connected game session."""

import struct

from wakfu_server.inventory_items import equipment_inventory, insertion
from wakfu_server.inventory_move import synchronization


def pending(store, account_id, character, generation=None):
    """Read pending orders, then load their committed inventory and wallet."""
    from wakfu_server import shop_feedback

    with store.connection() as db:
        feedback = shop_feedback.pending(db, account_id, character, generation)
        orders = db.execute(
            "SELECT id, item_uid FROM shop_orders "
            "WHERE account_id=%s AND character_id=%s AND notified_at IS NULL "
            "ORDER BY created_at, id LIMIT 100",
            (account_id, character["id"]),
        ).fetchall()
        if not orders:
            if feedback is None:
                return None
            revision, packet = feedback
            return dict(
                character=character,
                packets=[packet],
                order_ids=[],
                feedback_revision=revision,
            )
        saved = store.character(account_id, character["id"], db)
        balance = db.execute(
            "SELECT kamas FROM account_wallets WHERE account_id=%s",
            (account_id,),
        ).fetchone()["kamas"]
    refreshed = dict(
        character,
        inventory_containers=saved["inventory_containers"],
        inventory_items=saved["inventory_items"],
        quest_items=saved.get("quest_items", []),
        kamas=balance,
    )
    purchased = {order["item_uid"] for order in orders}
    previous = {item["uid"]: item for item in character["inventory_items"]}
    packets = []
    for item in refreshed["inventory_items"]:
        uid = item["uid"]
        if uid not in purchased:
            continue
        before = previous.get(uid)
        if before is None:
            packets.append(insertion(item, notification=True))
        elif before["reference"] == item["reference"]:
            # Publish once per acquired UID, even for several orders before a poll.
            delta = item["quantity"] - before["quantity"]
            if delta > 0:
                packets.append((12470, struct.pack(">qh", uid, delta)))
    from wakfu_server.items.quest_inventory import changes as quest_changes

    packets.extend(quest_changes(character, refreshed))
    packets.extend(
        [
            synchronization(refreshed),
            equipment_inventory(refreshed),
            (12753, struct.pack(">q", balance)),
        ]
    )
    if feedback is not None:
        packets.append(feedback[1])
    return dict(
        character=refreshed,
        packets=packets,
        order_ids=[order["id"] for order in orders],
        feedback_revision=feedback[0] if feedback is not None else None,
    )


def acknowledge(
    store, account_id, character_id, order_ids, generation=None, feedback_revision=None
):
    """Return one chat notice for newly acknowledged physical deliveries only."""
    if not order_ids and feedback_revision is None:
        return
    from wakfu_server import shop_feedback

    with store.connection() as db:
        shop_feedback.acknowledge(
            db, account_id, character_id, generation, feedback_revision
        )
        acknowledged = db.execute(
            "UPDATE shop_orders AS o SET notified_at=now() "
            "WHERE account_id=%s AND character_id=%s AND id=ANY(%s) "
            "AND notified_at IS NULL "
            "RETURNING EXISTS (SELECT 1 FROM inventory_items i "
            "WHERE i.uid=o.item_uid AND i.character_id=o.character_id "
            "AND i.reference=o.item_ref) AS in_bag",
            (account_id, character_id, order_ids),
        ).fetchall()
    # Only the winning acknowledgement can send this optional clarification.
    count = sum(row["in_bag"] for row in acknowledged)
    if count:
        from wakfu_server import wire

        message = (
            "Your purchase went straight to your inventory. No gift to claim."
            if count == 1
            else f"{count} purchases went straight to your inventory. No gifts to claim."
        )
        return 674, wire.chat(dict(id=character_id, name="Shop"), message)
