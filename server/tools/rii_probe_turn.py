"""Relate Rii probe inputs to the checkpoint that actually owns their turn."""

import struct


def owns_turn(snapshot, actor_id, expected_turn=None):
    if not snapshot or snapshot["phase"] != "active":
        return False
    order = snapshot.get("order") or ()
    index = snapshot.get("turn_index", -1)
    return (
        0 <= index < len(order)
        and order[index] == actor_id
        and snapshot.get("runtime", {}).get("awaiting_ack") is None
        and (expected_turn is None or snapshot.get("turn_id") == expected_turn)
    )


def movement_correction(messages, fight_id, actor_id):
    for opcode, body in messages:
        if opcode == 13887 and len(body) == 22:
            fight, actor, x, y, z = struct.unpack(">iqiih", body)
            if (fight, actor) == (fight_id, actor_id):
                return x, y, z
    return None


def action_observed(before, after, opcode, body, fight_id, messages):
    if not after:
        return False
    actor_id = struct.unpack_from(">q", body)[0]
    expected = {12161: 13624, 13260: 12588}[opcode]
    for op, raw in messages:
        if op != expected or len(raw) < 20:
            continue
        if struct.unpack_from(">i8xq", raw) != (fight_id, actor_id):
            continue
        if opcode == 13260 and (len(raw) < 34 or raw[20:28] != body[8:16]):
            continue
        break
    else:
        return False
    if after["phase"] == "finished":
        return True
    if opcode == 12161:
        # A previous turn ACK or another actor's update can change the action
        # counters while the attempted move is still in flight.
        key = str(actor_id)
        return before["actors"][key]["position"] != after["actors"][key]["position"]
    return after["actors"] != before["actors"] or any(
        after.get("runtime", {}).get(field, 0) > before.get("runtime", {}).get(field, 0)
        for field in ("action_id", "native_action_id")
    )
