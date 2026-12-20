"""PostgreSQL arena cap, read afresh when a fight is created."""


def public_wild_group(store, key):
    """Require a positive ecology birth record, never infer from the breed."""
    if key[1] != 0:
        return False
    with store.connection() as db:
        row = db.execute(
            "SELECT source_kind FROM monster_group_birth_homes "
            "WHERE map_id=%s AND instance_id=%s AND group_id=%s",
            key,
        ).fetchone()
    return bool(
        row
        and row["source_kind"]
        in {
            "initial_population",
            "planting",
            "reproduction_birth",
            "reproduction_parent",
            "genesis_scope",
        }
    )


def size_range(db):
    row = db.execute(
        "SELECT value FROM settings WHERE name='combat_arena_size_range'"
    ).fetchone()
    value = None if row is None else row["value"]
    if (
        not isinstance(value, dict)
        or set(value) != {"minimum", "maximum"}
        or any(type(value[key]) is not int for key in value)
        or not 7 <= value["minimum"] <= value["maximum"] <= 50
    ):
        raise ValueError("Invalid PostgreSQL combat arena size range")
    return value["minimum"], value["maximum"]


def cell_budget(db):
    row = db.execute(
        "SELECT value FROM settings WHERE name='combat_arena_cell_budget'"
    ).fetchone()
    value = None if row is None else row["value"]
    # Preserve the native 30 x 30 duel minimum and existing wire-tested ceiling.
    if type(value) is not int or not 900 <= value <= 2500:
        raise ValueError("Invalid PostgreSQL combat arena cell budget")
    return value
