"""One carried key per private dungeon gate, shared by the whole instance."""

from hashlib import sha256

from wakfu_server.achievements import storage
from wakfu_server.inventory_items import _lease
from wakfu_server.native_generic_rewards import _payment
from wakfu_server.simple_item_actions import _idle


def _key(instance_id, gate):
    return f"dungeon-keyed-gate:{instance_id}:{gate.receipt_id}"


def _receipt(instance_id, gate, payer):
    evidence = dict(
        instance_id=instance_id,
        dungeon_id=gate.dungeon_id,
        version=gate.version,
        map_id=gate.map_id,
        object_id=gate.receipt_id,
        descriptor=gate.descriptor,
        payer=payer,
        reference=gate.item,
        quantity=1,
    )
    if not gate.consume:
        evidence["consumed"] = False
    return evidence


def opened(db, instance_id, gate):
    """Look up only this instance's roster, including payers who have left."""
    rows = db.execute(
        "SELECT e.character_id,e.signature,e.payload FROM dungeon_instance_members m "
        "JOIN character_achievement_events e ON e.character_id=m.character_id "
        "AND e.event_key=%s WHERE m.instance_id=%s",
        (_key(instance_id, gate), instance_id),
    ).fetchall()
    if not rows:
        return False
    row = rows[0]
    expected = _receipt(instance_id, gate, row["character_id"])
    if (
        len(rows) != 1
        or row["payload"] != expected
        or row["signature"] != sha256(storage._json(expected).encode()).hexdigest()
    ):
        raise ValueError("Dungeon gate payment receipt does not match this gate")
    return True


def settle(store, character, gate, *, generation):
    """Serialize competing members on the run before checking or charging."""
    from wakfu_server.dungeon_keyed_gate import GATES

    if gate != GATES.get(gate.map_id, {}).get(gate.object_id):
        raise ValueError("Unregistered dungeon gate payment")
    account, actor = character["account_id"], character["id"]
    instance = character["instance_id"]
    with store.connection() as db:
        _lease(store, db, account, generation, actor)
        current = db.execute(
            "SELECT c.map_id,c.x,c.y,c.z FROM characters c "
            "JOIN dungeon_instances i USING(instance_id) "
            "JOIN dungeon_room_runs r USING(instance_id) "
            "JOIN dungeon_instance_members m ON m.instance_id=i.instance_id "
            "AND m.character_id=c.id "
            "WHERE c.id=%s AND i.instance_id=%s AND i.status='active' "
            "AND i.definition_id=%s AND i.context_route_key=%s "
            "AND i.context_policy_version=%s AND m.status='active' "
            "AND r.status='active' AND m.session_generation=%s FOR UPDATE OF i,m,r",
            (
                actor,
                instance,
                gate.dungeon_id,
                f"native_dungeon_{gate.dungeon_id}",
                gate.version,
                generation,
            ),
        ).fetchone()
        if current is None or current["map_id"] != gate.map_id:
            raise ValueError("The gate requires active membership in this dungeon")
        if tuple(current[k] for k in "xyz") != gate.approach:
            raise ValueError("Stand at the dungeon gate to use the key")
        _idle(db, actor, store.now())
        if opened(db, instance, gate):
            return store.character(account, actor, db), []
        if gate.consume:
            saved, packets, _ = _payment(
                db, store, character, dict(group_cod=gate.item, group_coe=1)
            )
        else:
            # Only an installed possession action may open without a debit.
            from wakfu_server import dungeon_entry_payment

            dungeon_entry_payment.require(db, (actor,), gate.item, 1)
            saved, packets = store.character(account, actor, db), []
        if not storage.record_event(
            db, actor, _key(instance, gate), _receipt(instance, gate, actor)
        ):
            raise ValueError("Dungeon gate payment was already recorded")
        return saved, packets
