"""Lease a native signed-short topology identity for an admitted encounter."""


def valid(value):
    return type(value) is int and 1 <= value <= 32767


def reserve(db, *, fight_id, map_id, preferred):
    """Lease an unused native topology slot for this fight transaction.

    The shared map lock still excludes older allocators. Current allocators
    serialize only contenders for the same slot, so constructing one fight's
    actors cannot stall all other starts on the map.
    """
    db.execute(
        "SELECT pg_advisory_xact_lock_shared(hashtextextended(%s,0))",
        ("wakemu.combat-topology:" + str(map_id),),
    )
    rows = db.execute(
        "SELECT p.layout->'wire_instance_id' AS wire_id "
        "FROM fight_placement_layouts p JOIN combat_fights f ON f.id=p.fight_id "
        "WHERE p.map_id=%s AND p.fight_id<>%s "
        "AND f.status IN ('placement','active')",
        (map_id, fight_id),
    ).fetchall()
    used = {row["wire_id"] for row in rows if valid(row["wire_id"])}

    def available(candidate):
        if candidate in used:
            return False
        locked = db.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS held",
            (f"wakemu.combat-topology-slot:{map_id}:{candidate}",),
        ).fetchone()
        if not locked["held"]:
            return False
        # Under the World connection's READ COMMITTED isolation another
        # allocator may have committed between our first read and the lock.
        return (
            db.execute(
                "SELECT 1 FROM fight_placement_layouts p "
                "JOIN combat_fights f ON f.id=p.fight_id "
                "WHERE p.map_id=%s AND p.fight_id<>%s "
                "AND f.status IN ('placement','active') "
                "AND p.layout->'wire_instance_id'=to_jsonb(%s::int) LIMIT 1",
                (map_id, fight_id, candidate),
            ).fetchone()
            is None
        )

    preferred = preferred if valid(preferred) else None
    if preferred is not None and available(preferred):
        return preferred
    for candidate in range(1, 32768):
        if candidate != preferred and available(candidate):
            return candidate
    raise ValueError("Native map has no free combat topology identity")
