"""Owned World facade for environmental instances and durable delivery."""

from contextlib import contextmanager

from wakfu_server.performance_profiler import PROFILER

from .environmental_runtime import integer
from . import environmental_presence as presence


def _inactive():
    return dict(
        instances=[],
        deliveries=[],
        inactive_scope=True,
        rewards=dict(delivered=[], capacity_pending=[], character=None),
    )


def _lock_owner(store, db, account_id, generation, character_id, *, background=False):
    """Match hero selection's account -> session -> character lock prefix."""
    # An optional read/refresh must not hold one owner row while queued for
    # another. NO KEY UPDATE also lets gameplay insert rows referencing it.
    lock = " FOR NO KEY UPDATE NOWAIT" if background else " FOR UPDATE"
    if (
        db.execute(
            "SELECT id FROM accounts WHERE id=%s" + lock, (account_id,)
        ).fetchone()
        is None
    ):
        raise ValueError("Missing environmental owner account")
    lease = db.execute(
        "SELECT character_id FROM sessions WHERE account_id=%s AND generation=%s "
        "AND expires_at>%s" + lock,
        (account_id, generation, store.now()),
    ).fetchone()
    if lease is None or lease["character_id"] != character_id:
        raise ValueError("Invalid environmental owner session")
    if background:
        if (
            db.execute(
                "SELECT id FROM characters WHERE id=%s AND account_id=%s "
                "AND deleted_at IS NULL" + lock,
                (character_id, account_id),
            ).fetchone()
            is None
        ):
            raise ValueError("Invalid environmental owner character")
    else:
        store.lock_character(db, account_id, generation, character_id)


def _clock(store, now_ms):
    value = int(store.now().timestamp() * 1000) if now_ms is None else now_ms
    return integer(value, "clock")


def _location(location):
    if type(location) is not dict:
        raise ValueError("Missing environmental location")
    result = dict(location)
    integer(result.get("map_id"), "map", minimum=1)
    integer(result.get("instance_id"), "world instance")
    if result.get("region_id") is not None:
        integer(result["region_id"], "region", minimum=1)
    return result


def _poll_owner(db, store, account_id, generation, character_id):
    """Read the eligibility inputs together, without reserving the session."""
    owner = db.execute(
        """
        SELECT c.level, EXISTS (
            SELECT 1 FROM account_hero_rosters r JOIN account_hero_slots h USING(account_id)
            WHERE r.account_id=s.account_id AND r.leader_id=s.character_id
        ) AS company, EXISTS (
            SELECT 1 FROM combat_fight_participants p JOIN combat_fights f ON f.id=p.fight_id
            WHERE p.account_id=s.account_id AND p.character_id=s.character_id
            AND f.status IN ('placement','active')
        ) AS fighting
        FROM sessions s JOIN characters c ON (c.account_id,c.id)=(s.account_id,s.character_id)
        WHERE s.account_id=%s AND s.generation=%s AND s.character_id=%s
          AND s.expires_at>%s AND c.deleted_at IS NULL
        """,
        (account_id, generation, character_id, store.now()),
    ).fetchone()
    if owner is None:
        raise ValueError("Invalid environmental owner session")
    if owner["fighting"]:
        raise ValueError("Environmental delivery requires an owned exploration scene")
    return owner


@contextmanager
def _refresh_transaction(store, identity, occupied, location, *, background):
    """Keep all tentative worker writes rollbackable until the final owner check."""
    span = (
        "environmental.poll_transaction"
        if background
        else "environmental.owner_transaction"
    )
    with PROFILER.span(span), store.connection() as db:
        if not background:
            _lock_owner(store, db, *identity)
            yield db, False
            return
        db.execute("SET LOCAL lock_timeout = '50ms'")
        before = _poll_owner(db, store, *identity)
        if before["company"]:
            # The selected socket will validate and lock the whole company.
            yield db, True
            return
        yield db, False
        # All ordinary owners lock before entering the scope. We already hold
        # the scope, so a contested owner MUST abort this poll without waiting.
        with PROFILER.span("environmental.poll_owner_validation"):
            _lock_owner(store, db, *identity, background=True)
            if _poll_owner(db, store, *identity) != before:
                raise ValueError("Environmental owner changed during preparation")
            account_id, generation, character_id = identity
            current = occupied[0].owned_location(
                character_id, generation, ecology_active=True
            )
            if (
                current is None
                or current["account_id"] != account_id
                or current["map_id"] != location["map_id"]
                or current["instance_id"] != location["instance_id"]
                or not presence.current(
                    occupied, location["map_id"], location["instance_id"]
                )
            ):
                raise ValueError("Environmental scope changed during preparation")
            if "x" in location and (current["x"], current["y"]) != (
                location["x"],
                location["y"],
            ):
                from wakfu_server.territory_cells import region_at

                try:
                    region = region_at(current["map_id"], current["x"], current["y"])
                except ValueError:
                    region = None
                if region != location["region_id"]:
                    raise ValueError("Environmental region changed during preparation")


def refresh(
    store,
    account_id,
    generation,
    character_id,
    *,
    location,
    now_ms=None,
    groups=None,
    background=False,
):
    """Refresh shared state. Only the socket owner can claim pending rewards."""
    from . import (
        environmental_storage,
        environmental_cleanup,
        environmental_company,
        environmental_resource_population,
    )

    location = _location(location)
    now_ms = _clock(store, now_ms)
    occupied = presence.capture(location["map_id"], location["instance_id"])
    if occupied is None:
        return _inactive()
    with _refresh_transaction(
        store,
        (account_id, generation, character_id),
        occupied,
        location,
        background=background,
    ) as (db, company):
        if not presence.current(occupied, location["map_id"], location["instance_id"]):
            return _inactive()
        if company:
            # Company publication can update the roster and active inventories.
            return {"requires_owner_delivery": True}
        hero_ids = (
            ()
            if background
            else environmental_company.loaded_ids(db, account_id, character_id)
        )
        for hero_id in sorted(hero_ids):
            store.lock_character(db, account_id, generation, hero_id, selected=False)
        if not background and (
            db.execute(
                "SELECT 1 FROM combat_fight_participants p JOIN combat_fights f ON f.id=p.fight_id "
                "WHERE p.account_id=%s AND p.character_id=ANY(%s) AND f.status IN ('placement','active') LIMIT 1",
                (account_id, [character_id, *hero_ids]),
            ).fetchone()
            is not None
        ):
            raise ValueError(
                "Environmental delivery requires an owned exploration scene"
            )
        snapshot = environmental_storage.refresh(
            db,
            account_id=account_id,
            character_id=character_id,
            location=location,
            now_ms=now_ms,
            groups=groups,
            wait_for_scope=not background,
        )
        if snapshot.get("inactive_scope"):
            return _inactive()
        if background:
            # Inventory replacements and mission completion belong to the
            # socket owner. They must not be prepared before a later action.
            if (
                any(
                    row["kind"] not in ("snapshot", "expired")
                    for row in snapshot["deliveries"]
                )
                or db.execute(
                    "SELECT 1 FROM environmental_reward_entitlements "
                    "WHERE account_id=%s AND character_id=%s AND claimed_at_ms IS NULL LIMIT 1",
                    (account_id, character_id),
                ).fetchone()
                is not None
            ):
                return {"requires_owner_delivery": True}
            rewards = dict(delivered=[], capacity_pending=[], character=None)
        else:
            rewards = environmental_storage.claim_pending(
                db,
                store,
                account_id=account_id,
                character_id=character_id,
                now_ms=now_ms,
            )
        result = dict(snapshot, rewards=rewards)
        if rewards["delivered"]:
            # Include the newly committed claim's outbox in this same response.
            result.update(
                environmental_storage.refresh(
                    db,
                    account_id=account_id,
                    character_id=character_id,
                    location=location,
                    now_ms=now_ms,
                    groups=groups,
                )
            )
        result["hero_rewards"] = {}
        for hero_id in hero_ids:
            hero_snapshot = environmental_storage.refresh(
                db,
                account_id=account_id,
                character_id=hero_id,
                location=location,
                now_ms=now_ms,
                groups=groups,
            )
            if hero_snapshot.get("inactive_scope"):
                return _inactive()
            hero_rewards = environmental_storage.claim_pending(
                db, store, account_id=account_id, character_id=hero_id, now_ms=now_ms
            )
            if hero_rewards["delivered"]:
                hero_snapshot = environmental_storage.refresh(
                    db,
                    account_id=account_id,
                    character_id=hero_id,
                    location=location,
                    now_ms=now_ms,
                    groups=groups,
                )
            hero_claimed = [
                row for row in hero_snapshot["deliveries"] if row["kind"] == "claimed"
            ]
            if hero_claimed:
                # The connection uses the native owned-hero entity refresh;
                # selected-player inventory messages would replace the wrong bag.
                hero_claimed[0]["hero_character"] = store.character(
                    account_id, hero_id, db
                )
            result["hero_rewards"][hero_id] = hero_rewards
            result["deliveries"].extend(hero_snapshot["deliveries"])
        claimed = [row for row in result["deliveries"] if row["kind"] == "claimed"]
        if claimed:
            from wakfu_server.combat_lifecycle import outside_progression
            from wakfu_server.inventory_items import equipment_inventory
            from wakfu_server.inventory_move import synchronization
            from wakfu_server.exploration_secrets import account_packet
            from wakfu_server import companions
            from wakfu_server.wire import account_kamas_update

            main_claimed = [
                row for row in claimed if row["character_id"] == character_id
            ]
            wallet = db.execute(
                "SELECT kamas FROM account_wallets WHERE account_id=%s", (account_id,)
            ).fetchone()
            # Reconstruct absolute state even after a failed socket send. Never
            # replay additive XP notifications or inventory insert operations.
            if main_claimed:
                saved = store.character(account_id, character_id, db)
                # Match combat-drop delivery: 13078 hydrates the equipment
                # registry, while 13713 replaces the actual owned bag contents.
                # Rebuild from current state on retries, never replay 12470
                # quantity deltas or grant the reward a second time.
                main_claimed[0]["packets"] = [
                    outside_progression(saved),
                    synchronization(saved),
                    equipment_inventory(saved),
                ]
                result["character"] = saved
            claimed[0]["packets"].extend(
                [
                    (12753, account_kamas_update(wallet["kamas"])),
                    companions.refresh_packet(companions.collection(db, account_id)),
                    account_packet(db, account_id),
                ]
            )
        result["released_memberships"] = environmental_cleanup.release_memberships(
            db,
            map_id=location["map_id"],
            instance_id=location["instance_id"],
            now_ms=now_ms,
        )
        result["retired_resources"] = environmental_resource_population.cleanup(
            db,
            map_id=location["map_id"],
            instance_id=location["instance_id"],
            now_ms=now_ms,
        )
        result["resource_publications"] = (
            environmental_resource_population.pending_publications(
                db,
                map_id=location["map_id"],
                instance_id=location["instance_id"],
                now_ms=now_ms,
            )
        )
        if groups is not None:
            from .environmental_group_population import cleanup

            result["retired_groups"] = cleanup(
                db,
                map_id=location["map_id"],
                instance_id=location["instance_id"],
                now_ms=now_ms,
            )
        if background:
            # Only snapshots and expirations reach this point on a worker.
            return result
        from .environmental_result_delivery import plan_result_delivery
        from . import mine_environmental_mission

        for delivery in result["deliveries"]:
            if delivery["kind"] != "completed":
                continue
            event = db.execute(
                "SELECT * FROM environmental_event_instances WHERE instance_id=%s",
                (delivery["instance_id"],),
            ).fetchone()
            participant = db.execute(
                "SELECT * FROM environmental_participants WHERE instance_id=%s AND character_id=%s",
                (delivery["instance_id"], delivery["character_id"]),
            ).fetchone()
            if mine_environmental_mission.matches(event, location):
                if delivery["character_id"] == character_id:
                    delivery["packets"].extend(
                        mine_environmental_mission.settle(
                            db, store, event, participant, delivery, location=location
                        )
                    )
                else:
                    # A loaded hero keeps its own mission and result delivery.
                    delivery["deferred_selected_result"] = True
            view = environmental_storage._view(
                db,
                event,
                environmental_storage._event_profile(db, event),
                participant,
                now_ms,
            )
            plan = plan_result_delivery(
                dict(delivery),
                view,
                account_id=account_id,
                character_id=delivery["character_id"],
            )
            if plan is not None:
                if delivery["character_id"] != character_id:
                    # Native result context belongs to the selected character.
                    # Preserve this outbox until its owner is selected, while
                    # separate claimed rows still refresh the loaded hero.
                    delivery["deferred_selected_result"] = True
                    continue
                from wakfu_server.wire import native_xp_rate_packet

                delivery["packets"].append(native_xp_rate_packet(view["xp_rate_bp"]))
                delivery["packets"].extend(plan["packets"])
                delivery["result_view"] = view
        return result


def acknowledge_resources(
    store,
    account_id,
    generation,
    character_id,
    *,
    location,
    publication_ids,
    now_ms=None,
):
    from . import environmental_resource_population

    location = _location(location)
    if presence.capture(location["map_id"], location["instance_id"]) is None:
        return 0
    if type(publication_ids) not in (tuple, list) or any(
        type(i) is not int or i <= 0 for i in publication_ids
    ):
        raise ValueError("Invalid environmental resource publication acknowledgement")
    with store.connection() as db:
        _lock_owner(store, db, account_id, generation, character_id)
        return environmental_resource_population.acknowledge(
            db,
            map_id=location["map_id"],
            instance_id=location["instance_id"],
            publication_ids=publication_ids,
            now_ms=_clock(store, now_ms),
        )


def acknowledge(store, account_id, generation, character_id, delivery_keys):
    from . import environmental_storage, environmental_company

    if type(delivery_keys) not in (list, tuple) or any(
        type(key) is not str or not key or len(key) > 200 for key in delivery_keys
    ):
        raise ValueError("Invalid environmental delivery acknowledgement")
    with store.connection() as db:
        _lock_owner(store, db, account_id, generation, character_id)
        # Current selection may acknowledge only itself and its loaded heroes.
        # A removed hero keeps its undelivered outbox for later re-admission.
        return sum(
            environmental_storage.acknowledge(
                db,
                account_id=account_id,
                character_id=identity,
                delivery_keys=tuple(dict.fromkeys(delivery_keys)),
            )
            for identity in (
                character_id,
                *environmental_company.loaded_ids(db, account_id, character_id),
            )
        )
