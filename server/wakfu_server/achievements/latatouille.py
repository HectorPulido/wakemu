"""Public Wabbit ration drops and their installed storeroom payment."""

CONSUMER = "wabbit_latatouille_storeroom"
PAYMENT = {
    "map_id": 1384,
    "object_id": 19887,
    "action_id": 0,
    "parameter": 0,
    "quest_id": 1513,
    "objective_id": 2832,
    "native_effect_reference": 368,
    "required_item": 17540,
    "required_quantity": 10,
}
COUNTER = {
    "quest_id": 1513,
    "objective_id": 2831,
    "event": {"kind": "combat_loot", "reference": 17540},
    "count": "quantity",
    "variable_id": 320,
    "maps": [1384],
    "instances": [0],
}


def qualifies(row):
    return (
        row["map_id"] == PAYMENT["map_id"]
        and row["quest_id"] == PAYMENT["quest_id"]
        and row["monster_reference"] in (2553, 2561)
        and row["item_reference"] == PAYMENT["required_item"]
        and row["consumer"] == {"kind": CONSUMER, "object_id": PAYMENT["object_id"]}
        and row.get("public_group")
        == {"required_objectives": [], "loot_objective_id": COUNTER["objective_id"]}
        and "dungeon_final" not in row
    )


def matches_payment(binding):
    return all(binding.get(key) == value for key, value in PAYMENT.items())


def limit_new_awards(db, character_id, decisions):
    """Share the remaining one-use ration demand across all of this owner's rolls."""
    reference = PAYMENT["required_item"]
    remaining = None
    kept = []
    for decision in decisions:
        if decision.item_reference == reference and decision.success:
            if remaining is None:
                # The caller holds the recipient lock and has ruled out receipt replay.
                owned = db.execute(
                    "SELECT quantity FROM character_quest_items "
                    "WHERE character_id=%s AND reference=%s",
                    (character_id, reference),
                ).fetchone()
                remaining = PAYMENT["required_quantity"] - (
                    owned["quantity"] if owned else 0
                )
            # Each pinned native row yields exactly one ration. Omit excess rows
            # before allocation so the report and durable deliveries agree.
            if remaining <= 0:
                continue
            remaining -= decision.quantity
        kept.append(decision)
    return tuple(kept)


def validate_consumer(db, row):
    """Authorize the complex loot only with both halves of the same publication."""
    if db is None or not qualifies(row):
        raise ValueError("Invalid Latatouille source")
    active = db.execute(
        "SELECT b.*, p.document->'bindings' AS bindings "
        "FROM mission_toolkit_active a JOIN mission_toolkit_profiles p USING(profile_id,version) "
        "JOIN quest_interactive_bindings b ON b.revision=p.native_revision "
        "WHERE a.profile_id='wabbit-latatouille' AND b.map_id=1384 "
        "AND b.object_id=19887 AND b.action_id=0 AND b.parameter=0"
    ).fetchone()
    if (
        not active
        or not matches_payment(active)
        or not any(
            all(binding.get(key) == value for key, value in COUNTER.items())
            for binding in active["bindings"]
        )
    ):
        raise ValueError("Missing Latatouille ration counter or payment")
