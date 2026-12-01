"""Observe native private dungeon entries through their durable travel receipts."""


def settle(db, store, character):
    if not character.get("instance_id"):
        return []

    row = db.execute(
        "SELECT o.event_id,i.definition_id,i.entry_map_id,i.entry_object_id,"
        "i.entry_destination_id FROM dungeon_instances i "
        "JOIN dungeon_instance_members m USING(instance_id) "
        "JOIN dungeon_transition_outbox o USING(instance_id,character_id) "
        "WHERE i.instance_id=%s AND i.status='active' AND i.start_map_id=%s "
        "AND m.character_id=%s AND m.status='active' "
        "AND o.transition_kind='enter' AND o.source_instance_id=0 "
        "AND o.source_map_id=i.entry_map_id "
        "AND o.destination_instance_id=i.instance_id "
        "AND o.destination_map_id=i.start_map_id "
        "ORDER BY o.event_id DESC LIMIT 1",
        (character["instance_id"], character["map_id"], character["id"]),
    ).fetchone()
    if row is None:
        return []

    from wakfu_server import dungeon_instances

    route = dungeon_instances.route_for_entry(
        row["entry_map_id"], row["entry_object_id"], row["entry_destination_id"]
    )
    if (
        route is None
        or route.definition_id != row["definition_id"]
        or route.start_map_id != character["map_id"]
    ):
        return []

    from . import mission_toolkit

    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"native-dungeon-admission:{row['event_id']}",
        kind="dungeon_entered",
        reference=route.definition_id,
    )


def from_worker(store, account_id, generation, character):
    from wakfu_server.paid_containers import _leased_owner

    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, character)
        current = store.character(account_id, character["id"], db)
        packets = settle(db, store, current)
        from wakfu_server.maps import kwismas_chain

        packets.extend(
            kwismas_chain.settle_workshop_admission(db, store, current, generation)
        )
        return packets
