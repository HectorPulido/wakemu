"""Explicit reviewed supplies on a genuinely accepted native NPC choice.

These declarations reconstruct missing server grants; they are not native
reward-field claims. Existing item writers retain inventory domains, binding,
capacity and wire semantics. The caller owns the account/session/character
locks, offered-choice validation and transaction rollback.
"""

from uuid import uuid4

POLICY = "reviewed-missing-server-supply-v1"
FIELD = "reviewed_item_grants"
REPLACEMENT_CYCLE = "reviewed-supply-replacement:"
_OTOMAI_DISCIPLE = -2251799934991695
_OTOMAI_GEAR_RECOVERY = {
    (4703, 11575): (1695, 20373, (9256, 12827, 14828), 2),
    (4704, 11577): (1708, 20374, (9550, 20668, 20675), 2),
    (4705, 11579): (2870, 20371, (17264, 17239, 18148), 20),
}
FIELDS = {
    "id",
    "policy",
    "reference_id",
    "action_id",
    "map_id",
    "node_id",
    "choice_id",
    "quest_id",
    "item_reference",
    "quantity",
    "required_completed",
    "blocked_objectives",
    "native_source_sha256",
    "evidence",
}


def validate(document, native):
    from wakfu_server.native_quest_complex_loot import dialogue_consumer_source, digest

    rows = document.get(FIELD, [])
    if not isinstance(rows, list):
        raise ValueError("Invalid reviewed NPC supply declarations")
    seen = set()
    placements = document.get("placements", [])
    for row in rows:
        if not isinstance(row, dict) or not FIELDS <= set(row) <= FIELDS | {
            "once_per_character"
        }:
            raise ValueError("Malformed reviewed NPC supply declaration")
        if (
            row["policy"] != POLICY
            or not isinstance(row["id"], str)
            or not 0 < len(row["id"]) <= 160
            or row["id"] in seen
            or not row["evidence"]
            or type(row.get("once_per_character", False)) is not bool
            or any(
                type(row[k]) is not int or row[k] <= 0
                for k in (
                    "reference_id",
                    "action_id",
                    "map_id",
                    "node_id",
                    "choice_id",
                    "quest_id",
                    "item_reference",
                    "quantity",
                )
            )
            or row["quantity"] > 32767
        ):
            raise ValueError("Invalid reviewed NPC supply identity")
        seen.add(row["id"])
        for field in ("required_completed", "blocked_objectives"):
            values = row[field]
            if (
                not isinstance(values, list)
                or len(set(values)) != len(values)
                or any(type(value) is not int or value <= 0 for value in values)
            ):
                raise ValueError("Invalid reviewed NPC supply progress guard")
        source = dialogue_consumer_source(row, native)
        if digest(source) != row["native_source_sha256"]:
            raise ValueError("Reviewed NPC supply lost its exact native source")
        matching = [
            p
            for p in placements
            if p["row"]["reference_id"] == row["reference_id"]
            and row["action_id"] in p["row"]["action_ids"]
            and p["row"]["map_id"] == row["map_id"]
            and p["row"]["instance_id"] == 0
            and any(
                edge[:2] == [row["node_id"], row["choice_id"]]
                or tuple(edge[:2]) == (row["node_id"], row["choice_id"])
                for edge in p["graph"]
            )
        ]
        if len(matching) != 1 or row["quest_id"] not in {
            q["d"] for q in document["definitions"]
        }:
            raise ValueError(
                "Reviewed NPC supply lacks its published native choice/quest"
            )
    return rows


def quantity(character, reference):
    """Count the freshly reloaded owner's actual carried and quest inventories."""
    total = 0
    for field, owner_field, owner in (
        ("inventory_items", "character_id", character["id"]),
        ("quest_items", "character_id", character["id"]),
        ("account_quest_items", "account_id", character["account_id"]),
    ):
        for item in character.get(field, ()):
            if item.get(owner_field) == owner and item.get("reference") == reference:
                value = item.get("quantity")
                if type(value) is not int or value < 0:
                    raise ValueError("Invalid owned NPC supply quantity")
                total += value
    return total


def eligible(row, character, state, *, instance_id=0):
    return (
        character["map_id"] == row["map_id"]
        and character.get("instance_id", 0) == instance_id
        and row["quest_id"] in state["running"]
        and row["quest_id"] not in state["completed"]
        and set(row["required_completed"]) <= set(state["completed"])
        and not set(row["blocked_objectives"]) & set(state["objectives"])
        and (
            row.get("once_per_character")
            or quantity(character, row["item_reference"]) == 0
        )
    )


def settle(db, store, character, document, actor, *, node_id, choice_id, instance_id=0):
    """Call only AFTER this exact source's real session choice was accepted."""
    from . import rewards, service, storage

    rows = [
        row
        for row in document.get(FIELD, ())
        if (row["reference_id"], row["map_id"], row["node_id"], row["choice_id"])
        == (actor["reference_id"], actor["map_id"], node_id, choice_id)
        and row["action_id"] in actor["action_ids"]
    ]
    if not rows:
        return []
    current = store.character(character["account_id"], character["id"], db)
    state = storage.load_locked(db, current["id"])
    packets = []
    for row in rows:
        if not eligible(row, current, state, instance_id=instance_id):
            continue
        fact = dict(
            policy=POLICY,
            contract=row["id"],
            actor_id=actor["actor_id"],
            node_id=node_id,
            choice_id=choice_id,
            item_reference=row["item_reference"],
            quantity=row["quantity"],
            native_source_sha256=row["native_source_sha256"],
        )
        event_key = "npc-supply:" + row["id"] + ":"
        entitlement = {"aeV": 5, "ckl": [row["item_reference"], row["quantity"]]}
        if row.get("once_per_character"):
            if not storage.record_event(db, current["id"], event_key + "once", fact):
                continue
            storage.enqueue_reward(
                db,
                current["id"],
                row["quest_id"],
                "reviewed-supply",
                row["id"],
                entitlement,
            )
            # Both the native choice and the pending supply survive a full bag.
            packets.extend(service.drain_rewards(db, store, current))
        elif any(
            pending["achievement_id"] == row["quest_id"]
            and pending["cycle_key"].startswith(REPLACEMENT_CYCLE)
            and (
                pending["reward_key"] == row["id"]
                or pending["payload"]["ckl"][:1] == [row["item_reference"]]
            )
            for pending in storage.pending_rewards(db, current["id"])
        ):
            packets.extend(service.drain_rewards(db, store, current))
        else:
            token = uuid4().hex
            try:
                with db.transaction():
                    granted = rewards._item(
                        db, store, current, row["item_reference"], row["quantity"]
                    )
            except rewards.RewardCapacity:
                storage.enqueue_reward(
                    db,
                    current["id"],
                    row["quest_id"],
                    REPLACEMENT_CYCLE + token,
                    row["id"],
                    entitlement,
                )
            else:
                packets.extend(granted)
            # The existing missing-only rules still allow genuine reacquisition.
            if not storage.record_event(db, current["id"], event_key + token, fact):
                raise ValueError("Reviewed NPC supply receipt conflicts")
        current = store.character(character["account_id"], character["id"], db)
    return packets


def settle_otomai_gear_recovery(db, store, character, placement, *, node_id, choice_id):
    """Exchange the native trophy basket after the selected owner's confirmation."""
    offer = _OTOMAI_GEAR_RECOVERY.get((node_id, choice_id))
    actor = placement["row"]
    if offer is None or actor["actor_id"] != _OTOMAI_DISCIPLE:
        return []
    from wakfu_server import native_generic_rewards
    from wakfu_server.dungeon_entry_payment import InsufficientEntranceItems
    from . import rewards, storage

    graph = placement["graph"]
    if (
        character["map_id"] != actor["map_id"]
        or character.get("instance_id", 0) != 0
        or not any(edge[2] == node_id for edge in graph)
        or not any(tuple(edge) == (node_id, choice_id, 0) for edge in graph)
    ):
        raise ValueError("Otomai gear recovery requires the published public Disciple.")
    quest, item, materials, quantity = offer
    if quest not in storage.load_locked(db, character["id"])["completed"]:
        raise ValueError(
            "Complete the matching Otomai hunt before recovering its gear."
        )

    packets = []
    try:
        with db.transaction():
            for material in materials:
                character, delta, _ = native_generic_rewards._payment(
                    db, store, character, {"group_cod": material, "group_coe": quantity}
                )
                packets.extend(delta)
            packets.extend(
                rewards.grant(db, store, character, {"aeV": 5, "ckl": [item, 1]})
            )
            if not storage.record_event(
                db,
                character["id"],
                f"otomai-scout-recovery:{uuid4().hex}",
                {
                    "actor_id": actor["actor_id"],
                    "quest_id": quest,
                    "choice_id": choice_id,
                    "item_reference": item,
                    "payment": [[material, quantity] for material in materials],
                },
            ):
                raise ValueError("Otomai gear recovery receipt conflicts.")
    except InsufficientEntranceItems as error:
        raise ValueError(
            f"Carry {quantity} of each requested trophy to recover this gear."
        ) from error
    return packets
