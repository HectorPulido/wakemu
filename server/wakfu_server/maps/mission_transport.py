"""Settle mission facts in the same transaction as native travel."""

from wakfu_server.objectives import lenaldix_expedition


def _changed(source, destination):
    return (source["map_id"], source.get("instance_id", 0)) != (
        destination["map_id"],
        destination.get("instance_id", 0),
    )


def departure_packets(db, store, source, destination):
    """A qualified movement's actual destination, evaluated at its origin."""
    if not _changed(source, destination):
        return []
    from uuid import uuid4
    from wakfu_server.achievements import mission_toolkit

    return mission_toolkit.settle(
        db,
        store,
        source,
        token="departure:" + uuid4().hex,
        kind="map_departure",
        reference=destination["map_id"],
    )


def arrival_packets(db, store, source, saved, *, companions=(), token=None):
    """Observe the actual saved map after its authenticated compare-and-set."""
    from uuid import uuid4
    from wakfu_server.achievements import mission_toolkit

    owners = ((source, saved),)
    if saved.get("instance_id", 0) == 0:
        owners = (*owners, *companions)
    packets = []
    for previous, current in owners:
        if not _changed(previous, current):
            continue
        packets.extend(
            mission_toolkit.settle(
                db,
                store,
                current,
                token=(
                    "travel:" + uuid4().hex
                    if token is None
                    else f"{token}:{current['id']}"
                ),
                kind="map_enter",
                reference=current["map_id"],
            )
        )
    return packets


def dungeon_exit_arrival_packets(db, store, source, saved, revision):
    """Commit and encode a public arrival for the durable exit delivery."""
    if saved["instance_id"] != 0:
        return []
    packets = arrival_packets(
        db,
        store,
        source,
        saved,
        token=f"dungeon-exit:{source['instance_id']}:{revision}",
    )
    return [(opcode, body.hex()) for opcode, body in packets]


def reconcile_sadida_arrival(db, store, character):
    """Credit the reviewed regional visit from a verified public location."""
    if (character["map_id"], character.get("instance_id", 0)) != (1264, 0):
        return []
    from uuid import uuid4
    from wakfu_server.achievements import mission_toolkit
    from wakfu_server.heroes import load_roster

    roster = load_roster(db, store, character["account_id"], character["id"])
    packets = []
    for owner in (character, *roster["heroes"]):
        if (owner["map_id"], owner.get("instance_id", 0)) != (1264, 0):
            continue
        packets.extend(
            mission_toolkit.settle(
                db,
                store,
                owner,
                f"sadida-presence:{uuid4().hex}",
                "map_enter",
                1264,
                only_profile="sadida-regional-4721-4722",
            )
        )
    return packets


def public_transition_locked(db, store, account_id, generation, source, destination):
    """Public NPC journeys share the caller's accepted-action SQL transaction."""
    packets = departure_packets(db, store, source, destination)
    companions = []
    saved = store.transition_map_in_transaction(
        db,
        account_id,
        generation,
        source["id"],
        source,
        destination,
        companion_arrivals=companions,
    )
    packets.extend(arrival_packets(db, store, source, saved, companions=companions))
    return store.character(account_id, saved["id"], db), packets


def _summit_quest_passage(db, store, account_id, generation, source, route):
    from wakfu_server.achievements import storage

    identity = (
        source["map_id"],
        route.get("interactive_element_id"),
        route.get("destination_id"),
    )
    if identity == (1149, 28483, 2871):
        quest, required = 3686, 7634
    elif identity in ((1124, 28488, 2874), (1146, 28490, 2875)):
        quest, required = 3692, 7652
    else:
        return
    store.lock_character(db, account_id, generation, source["id"], selected=True)
    state = storage.load_locked(db, source["id"])
    if quest in state["running"] and required not in state["objectives"]:
        raise ValueError("Finish the current quest step before taking this passage")


def transition(
    store,
    account_id,
    generation,
    source,
    route,
    *,
    native_zaap,
    incarnam_exit=False,
    authorize=None,
):
    """Move an owned character and apply any qualified zone or Zaap events.

    ``route`` has already passed the transport resolver and its authorization.
    A rejected transition or failed mission settlement rolls back both together.
    Returned packets are sent only after the destination scene is published.
    """
    from wakfu_server.achievements import rii_dojo_arrival, zone_missions

    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        if authorize is not None:
            store.lock_character(
                db, account_id, generation, source["id"], selected=True
            )
            current = store.character(account_id, source["id"], db)
            authorize(db, store, current, source, route)
        if incarnam_exit:
            from wakfu_server.achievements import storage

            store.lock_character(
                db, account_id, generation, source["id"], selected=True
            )
            current = store.character(account_id, source["id"], db)
            state = storage.load_locked(db, source["id"])
            receipt = db.execute(
                "SELECT 1 FROM character_achievement_events WHERE character_id=%s "
                "AND event_key=%s",
                (source["id"], "incarnam-final-fight:won"),
            ).fetchone()
            if (
                current.get("map_id") != 1361
                or 5139 not in state["running"]
                or receipt is None
                or route["destination"].get("map_id") != 1385
            ):
                raise ValueError("Incarnam final scene is not eligible for departure")
        _summit_quest_passage(db, store, account_id, generation, source, route)
        if source["map_id"] == 1242 and route.get("interactive_element_id") == 31066:
            from wakfu_server.achievements import resonance_defense

            route = resonance_defense.hq_continuation(
                db, store, account_id, generation, source, route
            )
        if source["map_id"] == 848 and route.get("interactive_element_id") == 22403:
            from wakfu_server.achievements import srambad_reunion

            route = srambad_reunion.hq_continuation(
                db, store, account_id, generation, source, route
            )
        departing = departure_packets(db, store, source, route["destination"])
        companions = []
        saved = store.transition_map_in_transaction(
            db,
            account_id,
            generation,
            source["id"],
            source,
            route["destination"],
            companion_arrivals=companions,
        )
        from wakfu_server.achievements import native_transport_objectives

        transport_packets = native_transport_objectives.on_transition(
            db, store, source, saved, route
        )
        if route.get("interactive_element_id") in lenaldix_expedition.TRAVEL_ELEMENTS:
            transport_packets = [
                *transport_packets,
                *lenaldix_expedition.optional(
                    db, lenaldix_expedition.transported, store, source, saved, route
                ),
            ]
        if transport_packets:
            saved = store.character(account_id, saved["id"], db)
        packets = departing + zone_missions.enter_rii(
            db, store, saved, previous_map=source["map_id"]
        )
        if source["map_id"] == 1465 and saved["map_id"] == 1361:
            from wakfu_server.achievements import incarnam_tutorial

            packets += incarnam_tutorial.enter(
                db, store, saved, previous_map=source["map_id"]
            )
        first_rii_arrival = bool(packets)
        packets += transport_packets
        if source["map_id"] != 1385 and saved["map_id"] == 1385:
            from wakfu_server.achievements import rii_class_mission

            packets += rii_class_mission.start(
                db, store, saved, previous_map=source["map_id"]
            )
        if (route.get("interactive_element_id"), route.get("destination_id")) == (
            34619,
            4560,
        ):
            from wakfu_server.achievements import rii_sanctuary

            packets += rii_sanctuary.enter(db, store, source, saved, route)
        if (
            saved["map_id"] == rii_dojo_arrival.DOJO_MAP
            and source["map_id"] != rii_dojo_arrival.DOJO_MAP
        ):
            # Native dojo script bootstrap: the client needs the scene actor
            # identities and the ready event before its lesson UI is valid.
            packets += rii_dojo_arrival.arrival_packets(rii_dojo_arrival.scene_uids(db))
        if native_zaap:
            from wakfu_server.achievements import transport_missions

            packets += transport_missions.on_native_transport(
                db, store, source, saved, route
            )
        packets += arrival_packets(db, store, source, saved, companions=companions)
        if _changed(source, saved) or companions:
            saved = store.character(account_id, saved["id"], db)
        if (
            source["map_id"] != 1385
            and saved["map_id"] == 1385
            and saved.get("instance_id", 0) == 0
        ):
            from wakfu_server import rii_scenario

            packets.append(rii_scenario.packet(rii_scenario.ENTRY))
            if first_rii_arrival:
                packets.append(rii_scenario.packet(rii_scenario.INTRO))
    return saved, packets
