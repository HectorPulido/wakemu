"""Achievement adapters consume authenticated settlement facts, never client kills."""

from psycopg.pq import TransactionStatus
from . import catalog, engine, rewards, storage, wire


def _owner(db, character):
    if db.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("Achievement settlement requires an active transaction")
    # Match existing account-cosmetic lock order, including disconnected heroes.
    row = db.execute(
        "SELECT id FROM accounts WHERE id=%s FOR UPDATE", (character["account_id"],)
    ).fetchone()
    own = db.execute(
        "SELECT id FROM characters WHERE id=%s AND account_id=%s AND deleted_at IS NULL FOR UPDATE",
        (character["id"], character["account_id"]),
    ).fetchone()
    if row is None or own is None:
        raise ValueError("Missing owned achievement character")


def _event(db, character, fight, original_monsters):
    participant = db.execute(
        "SELECT p.team,f.status,f.fight_kind FROM combat_fight_participants p "
        "JOIN combat_fights f ON f.id=p.fight_id WHERE p.fight_id=%s "
        "AND p.character_id=%s AND p.account_id=%s",
        (fight.id, character["id"], character["account_id"]),
    ).fetchone()
    actor = fight.actors.get(character["id"])
    if (
        fight.phase != "finished"
        or fight.winner not in (0, 1)
        or participant is None
        or participant["status"] != "finished"
        or participant["fight_kind"] != "pve"
        or participant["team"] != fight.winner
        or actor is None
        or not actor.controlled
        or actor.owner_id != character["account_id"]
        or actor.team != fight.winner
        or getattr(actor, "pve_withdrawn", False)
    ):
        raise ValueError("Achievement requires a durable winning participant")
    registrations = getattr(fight, "native_summon_registrations", {})
    if not isinstance(registrations, dict):
        raise ValueError("Invalid authoritative summon registry")
    identities, breeds = set(), []
    for monster in original_monsters:
        identity, breed = monster["id"], monster["ref"]
        target = fight.actors.get(identity)
        if (
            type(identity) is not int
            or identity in identities
            or target is None
            or type(breed) is not int
            or breed <= 0
            or identity in registrations
            or target.controlled
            or target.team == fight.winner
            or target.hp > 0
        ):
            raise ValueError(
                "Achievement kill roster must contain distinct defeated original monsters"
            )
        identities.add(identity)
        breeds.append((identity, breed))
    encounter = db.execute(
        "SELECT i.definition_id FROM dungeon_room_encounters e JOIN dungeon_instances i "
        "ON i.instance_id=e.instance_id JOIN dungeon_instance_members m ON m.instance_id=i.instance_id "
        "WHERE e.fight_id=%s AND e.status='victory' AND e.result->>'completed'='true' "
        "AND m.character_id=%s AND m.party_id=i.party_id",
        (fight.id, character["id"]),
    ).fetchone()
    return {
        "fight_id": fight.id,
        "original_breeds": [breed for _, breed in sorted(breeds)],
        "original_monsters": [[identity, breed] for identity, breed in sorted(breeds)],
        "completed_dungeon_id": (
            None if encounter is None else encounter["definition_id"]
        ),
    }


def drain_rewards(db, store, character, *, notice_for=()):
    """Retry durable entitlements; capacity never discards a reward or fight."""
    packets, _ = retry_rewards(db, store, character, notice_for=notice_for)
    return packets


def retry_rewards(db, store, character, *, notice_for=()):
    """Return incremental packets and whether a bag reward remains deferred."""
    _owner(db, character)
    start_level = store.character(character["account_id"], character["id"], db)["level"]
    packets = []
    bag_full = False
    newly_deferred = False
    for pending in storage.pending_rewards(db, character["id"]):
        try:
            with db.transaction():
                current = store.character(character["account_id"], character["id"], db)
                granted = rewards.grant(
                    db, store, current, pending["payload"], entitlement=pending
                )
                storage.mark_reward_delivered(
                    db,
                    character["id"],
                    pending["achievement_id"],
                    pending["cycle_key"],
                    pending["reward_key"],
                )
        except rewards.RewardCapacity as error:
            if isinstance(error, rewards.BagRewardCapacity):
                bag_full = True
                if (
                    notice_for
                    and (
                        pending["achievement_id"],
                        pending["cycle_key"],
                        pending["reward_key"],
                    )
                    in notice_for
                ):
                    newly_deferred = True
            continue
        packets.extend(granted)
    from . import mission_character_events

    packets.extend(
        mission_character_events.level_changed(db, store, character, start_level)
    )
    if newly_deferred and wire.BAG_REWARD_NOTICE not in packets:
        packets.append(wire.BAG_REWARD_NOTICE)
    return packets, bag_full


def settle(db, store, character, fight, original_monsters):
    """Called after final room settlement, inside the existing reward transaction.

    The original roster is supplied by the authoritative fight constructor, not
    rebuilt from dynamic actors, client packets, names or summoned copies.
    """
    _owner(db, character)
    event = _event(db, character, fight, original_monsters)
    key = f"fight:{fight.id}"
    before = storage.load_locked(db, character["id"])
    fresh = storage.record_event(db, character["id"], key, event)
    packets = []
    notification_key = None
    if fresh:
        now_ms = int(store.now().timestamp() * 1000)
        after, intents, objectives, completed = engine.advance(
            before, event, catalog.load(db), now_ms=now_ms
        )
        for identity, reward in intents:
            rewards.validate(reward)
            storage.claim_reward(
                db, character["id"], identity, "once", reward["d"], reward
            )
        storage.store(db, character["id"], after)
        from wakfu_server.custom_tasks.external import enqueue_fact

        enqueue_fact(
            db,
            character["account_id"],
            character["id"],
            f"combat-completed:{fight.id}",
            {
                "kind": "combat_completed",
                "fight_id": fight.id,
                "fight_kind": "pve",
                "won": True,
                "map_id": character["map_id"],
                "dungeon_id": event["completed_dungeon_id"],
            },
        )
        if event["completed_dungeon_id"] is not None:
            enqueue_fact(
                db,
                character["account_id"],
                character["id"],
                f"dungeon-completed:{fight.id}",
                {
                    "kind": "dungeon_completed",
                    "fight_id": fight.id,
                    "dungeon_id": event["completed_dungeon_id"],
                },
            )
        for achievement_id in completed:
            enqueue_fact(
                db,
                character["account_id"],
                character["id"],
                f"achievement-completed:{achievement_id}",
                {"kind": "achievement_completed", "achievement_id": achievement_id},
            )
        packets.extend(
            wire.changes(character["id"], before, after, objectives, completed, now_ms)
        )
        from wakfu_server.guild_daily_quests import settle_combat

        packets.extend(settle_combat(db, store, character, fight, event))
        # Persist the eligibility snapshot with the fight, before processing it
        # in a separate savepoint. A replay can retry this receipt only.
        from .combat_missions import stage as stage_combat_missions

        try:
            with db.transaction():
                stage_combat_missions(db, store, character, event)
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Combat mission receipt failed for character %s fight %s",
                character["id"],
                fight.id,
            )
    if fresh:
        from . import enurado_combat_charge, mission_toolkit, pandora_combat_charge

        if getattr(fight, "rift_wave_state", None) is not None:
            from . import rift_missions

            packets.extend(rift_missions.won(db, store, character, fight))
        packets.extend(
            enurado_combat_charge.settle(
                db, store, character, fight, original_monsters, before
            )
        )
        packets.extend(
            pandora_combat_charge.settle(
                db, store, character, fight, original_monsters, before
            )
        )
        try:
            with db.transaction():
                packets.extend(
                    mission_toolkit.settle_combat(
                        db,
                        store,
                        character,
                        fight_id=event["fight_id"],
                        breeds=event["original_breeds"],
                    )
                )
                from . import combat_loot_events

                packets.extend(
                    combat_loot_events.settle_received(
                        db, store, character, fight_id=event["fight_id"]
                    )
                )
                if event["completed_dungeon_id"] is not None:
                    packets.extend(
                        mission_toolkit.settle(
                            db,
                            store,
                            character,
                            token=f"fight:{event['fight_id']}",
                            kind="dungeon_completed",
                            reference=event["completed_dungeon_id"],
                        )
                    )
                    from . import moon_relic_steles, native_dungeon_achievements

                    packets.extend(
                        native_dungeon_achievements.settle(
                            db, store, character, event, fight=fight
                        )
                    )
                    packets.extend(
                        moon_relic_steles.settle(db, store, character, fight, event)
                    )
                    from wakfu_server import dungeon_aguabrial_intervention

                    packets.extend(
                        dungeon_aguabrial_intervention.settle(
                            db, store, character, fight, event
                        )
                    )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Mission combat event failed for character %s fight %s",
                character["id"],
                fight.id,
            )
    if fresh and event["completed_dungeon_id"] in (47, 143, 147):
        from . import pandalucia_dungeon_wins

        try:
            with db.transaction():
                pandalucia_packets = pandalucia_dungeon_wins.settle(
                    db, store, character, fight, event, before
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Pandalucia dungeon journal failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(pandalucia_packets)
    if (
        event["completed_dungeon_id"] is not None
        and 207 <= event["completed_dungeon_id"] <= 219
    ):
        from . import neo_raid_hunts

        try:
            with db.transaction():
                neo_packets = neo_raid_hunts.settle(db, store, character, fight, event)
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Neo raid journal failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(neo_packets)
    if fresh and event["completed_dungeon_id"] is not None:
        from . import ogrest_wrath_dungeons

        try:
            with db.transaction():
                wrath_packets = ogrest_wrath_dungeons.settle(
                    db, store, character, fight, event, before
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Wrath dungeon journal failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(wrath_packets)
    if fresh and event["completed_dungeon_id"] in (139, 144, 149, 153):
        from . import crimson_dungeon_wins

        try:
            with db.transaction():
                crimson_packets = crimson_dungeon_wins.settle(
                    db, store, character, fight, event, before
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Crimson dungeon journal failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(crimson_packets)
    if (
        fresh
        and 4881 in before["running"]
        and event["completed_dungeon_id"] in (155, 159, 161, 163, 166)
    ):
        from . import turquoise_dungeon_wins

        try:
            with db.transaction():
                turquoise_packets = turquoise_dungeon_wins.settle(
                    db, store, character, fight, event, before
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Turquoise dungeon journal failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(turquoise_packets)
    if (
        fresh
        and 4277 in before["running"]
        and event["completed_dungeon_id"] in (49, 82, 85)
    ):
        from . import forfut_dungeon_wins

        try:
            with db.transaction():
                belt_packets = forfut_dungeon_wins.settle(
                    db, store, character, fight, event, before
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Forfut dungeon journal failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(belt_packets)
    if fresh and event["completed_dungeon_id"] == 89 and 3881 in before["running"]:
        from . import ouginak_dungeon_wins

        try:
            with db.transaction():
                ouginak_packets = ouginak_dungeon_wins.settle(
                    db, store, character, fight, event, before
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Ouginak dungeon journal failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(ouginak_packets)
    if fresh and event["completed_dungeon_id"] in (197, 198, 199, 200, 201, 203):
        from wakfu_server import misty_isle_ebony

        try:
            with db.transaction():
                ebony_packets = misty_isle_ebony.settle(
                    db, store, character, fight, event, before
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Misty Isle Ebony dungeon journal failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(ebony_packets)
    if fresh:
        from .ruel_story import settle_trace_fight

        try:
            with db.transaction():
                packets.extend(settle_trace_fight(db, store, character, event))
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Ruel trace settlement failed for character %s fight %s",
                character["id"],
                fight.id,
            )
    if fresh:
        # Only an already assigned Ruel hunt may consume this authenticated
        # fresh victory. A later assignment cannot backfill an older fight.
        from .ruel_hunts import settle as settle_ruel_hunt

        try:
            with db.transaction():
                ruel_packets = settle_ruel_hunt(db, store, character, event)
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Ruel hunt settlement failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(ruel_packets)
    if fresh and character["map_id"] in (527, 546):
        from . import spring_missions

        try:
            with db.transaction():
                spring_packets = spring_missions.settle_combat(
                    db, store, character, event, before
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Spring settlement failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(spring_packets)
    # A replay may process an existing pending receipt, but never creates one.
    # Isolate failures so the fight and all other rewards remain durable.
    from .combat_missions import settle as settle_combat_missions

    try:
        with db.transaction():
            mission_packets = settle_combat_missions(db, store, character, event)
    except Exception:
        import logging

        logging.getLogger(__name__).exception(
            "Combat mission settlement failed for character %s fight %s",
            character["id"],
            fight.id,
        )
    else:
        packets.extend(mission_packets)
    if character.get("map_id") == 747:
        from . import spring_temple

        try:
            with db.transaction():
                temple_packets = spring_temple.settle(db, store, character, event)
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Spring Temple settlement failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(temple_packets)
    if event["completed_dungeon_id"] == 1000443:
        from . import halouine_witch_quest

        try:
            with db.transaction():
                witch_packets = halouine_witch_quest.settle(db, store, character, event)
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Witch Hunt settlement failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(witch_packets)
    if event["completed_dungeon_id"] is not None:
        from . import local_etnop_daily

        try:
            with db.transaction():
                etnop_packets = local_etnop_daily.settle(
                    db, store, character, fight, event
                )
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Etnop daily settlement failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(etnop_packets)
        # The native fight receipt above is the sole source for recurring
        # victories. Keep this independent of combat settlement: a missing or
        # stale recurring contract must not roll back a legitimate fight.
        # Replays may retry this step; its own receipt and rewards are durable
        # and idempotent.
        from wakfu_server.objectives.environmental_recurring_storage import (
            settle_combat as settle_recurring,
        )

        try:
            with db.transaction():
                from wakfu_server.objectives.recurring_combat_auto import (
                    accept_matching,
                )

                try:
                    # A malformed optional auto-accept policy must not prevent
                    # already accepted recurring missions from settling.
                    with db.transaction():
                        accepted_packets = accept_matching(
                            db, store, character, fight, event
                        )
                except Exception:
                    import logging

                    logging.getLogger(__name__).exception(
                        "Automatic recurring acceptance failed for character %s fight %s",
                        character["id"],
                        fight.id,
                    )
                    accepted_packets = []
                recurring = settle_recurring(db, store, character, fight, event)
        except Exception:
            import logging

            logging.getLogger(__name__).exception(
                "Recurring hunter settlement failed for character %s fight %s",
                character["id"],
                fight.id,
            )
        else:
            packets.extend(accepted_packets)
            packets.extend(recurring["packets"])
            from wakfu_server.objectives import moon_weekly_prerequisite

            if moon_weekly_prerequisite.WEEKLY in recurring["completed"]:
                try:
                    with db.transaction():
                        followup = moon_weekly_prerequisite.reconcile(
                            db, store, character
                        )
                except Exception:
                    import logging

                    logging.getLogger(__name__).exception(
                        "Moon weekly prerequisite settlement failed for character %s",
                        character["id"],
                    )
                else:
                    packets.extend(followup)
    packets.extend(drain_rewards(db, store, character))
    if 5144 in before["running"]:
        # The fight reward or an achievement reward may have raised the real
        # level. Resolve the reminder only after both have been settled.
        current = store.character(character["account_id"], character["id"], db)
        if current["level"] >= 30:
            from .rii_class_mission import reached_level

            packets.extend(reached_level(db, store, current, current["level"]))
    if packets:
        # Each actual batch has its own durable identity, including reward retries.
        import hashlib

        envelopes = [
            {"opcode": opcode, "payload_hex": body.hex()} for opcode, body in packets
        ]
        digest = hashlib.sha256(str(envelopes).encode()).hexdigest()
        notification_key = key + ":" + digest
        storage.enqueue_notifications(db, character["id"], notification_key, envelopes)
    return {
        "packets": packets,
        "replay": not fresh,
        "notification_key": notification_key,
    }


def snapshot(db, character_id):
    from wakfu_server.guild_daily_quests import synchronize
    from . import misty_sanctuary_missions

    synchronize(db, character_id)
    from wakfu_server.objectives import environmental_recurring_storage as recurring

    active_recurring = db.execute(
        "SELECT 1 FROM recurring_hunter_acceptances WHERE character_id=%s AND expired_at_ms IS NULL LIMIT 1",
        (character_id,),
    ).fetchone()
    if active_recurring:
        owner = db.execute(
            "SELECT account_id FROM characters WHERE id=%s", (character_id,)
        ).fetchone()
        if owner is None:
            raise ValueError("Missing recurring hunter owner")
        recurring.synchronize(
            db, None, {"id": character_id, "account_id": owner["account_id"]}
        )
    state = misty_sanctuary_missions.synchronize(
        db, character_id, storage.load_locked(db, character_id)
    )
    running = sorted(
        (set(state["running"]) | set(catalog.load(db)["definitions"]))
        - set(state["completed"])
    )
    if state["running"] != running:
        state["running"] = running
        if "active" in state:
            state["active"] = sorted(set(state["active"]) | set(running))
        storage.store(db, character_id, state)
    from wakfu_server.guild_daily_quests import activation_dates

    dates = activation_dates(db, character_id)
    if active_recurring:
        dates.update(recurring.activation_dates(db, character_id))
    return _journal_section(db, state, dates, character_id)


def _journal_section(db, state, dates, character_id):
    from . import misty_sanctuary_missions

    state, sanctuary_dates = misty_sanctuary_missions.project(db, state, character_id)
    if sanctuary_dates:
        dates = {**dates, **sanctuary_dates}
    # Include actual acceptance timestamps for periodic dialogue turn-ins so
    # the native client can evaluate their running period after reconnect.
    if character_id is not None and state["running"]:
        rows = db.execute(
            "SELECT DISTINCT ON (definition_id) definition_id,accepted_at_ms "
            "FROM character_recurring_mission_cycles WHERE character_id=%s "
            "AND definition_id=ANY(%s) ORDER BY definition_id,cycle_index DESC",
            (character_id, state["running"]),
        ).fetchall()
        dates = dict(dates)
        dates.update({row["definition_id"]: row["accepted_at_ms"] for row in rows})
    # Reuse durable Rii acceptance times after reconnect.
    for identity, event_key in (
        (5135, "incarnam-start:5135"),
        (5136, "incarnam-start:5136"),
        (5137, "incarnam-start:5137"),
        (5138, "incarnam-start:5138"),
        (5139, "incarnam-start:5139"),
        (5160, "zone-entry-mission:5160"),
        (5146, "zone-entry-mission:5146"),
        (5144, "rii-class-reminder:start"),
        (5161, "rii-departure-activation:5161"),
        (5163, "rii-fresco-activation:5163"),
    ):
        if (
            character_id is None
            or identity not in state["running"] + state["completed"]
        ):
            continue
        receipt = db.execute(
            "SELECT payload FROM character_achievement_events "
            "WHERE character_id=%s AND event_key=%s",
            (character_id, event_key),
        ).fetchone()
        if receipt is not None:
            accepted_at = receipt["payload"].get("accepted_at_ms")
            if type(accepted_at) is int and 0 <= accepted_at < 2**63:
                dates = dict(dates)
                dates.setdefault(identity, accepted_at)
    # The optional preview changes only bytes sent to this specific character.
    preview = db.execute(
        "SELECT value FROM settings WHERE name=%s", ("mission_journal_preview",)
    ).fetchone()
    preview_active, preview_completed = (), ()
    if preview is not None:
        value = preview["value"]
        if (
            isinstance(value, dict)
            and value.get("character_id") == character_id
            and value.get("schema") == "mission_journal_preview_v1"
        ):
            preview_active = set(value.get("active", ())) & set(state["completed"])
            preview_completed = value.get("completed", ())
    return wire.section(
        state,
        activation_dates=dates,
        preview_active=preview_active,
        preview_completed=preview_completed,
    )


def track(db, character, achievement_id, enabled):
    _owner(db, character)
    if (
        type(enabled) is not bool
        or type(achievement_id) is not int
        or achievement_id <= 0
    ):
        raise ValueError("Unknown or unqualified tracked achievement")
    state = storage.load_locked(db, character["id"])
    if (
        achievement_id not in state["running"]
        and achievement_id not in catalog.load(db)["definitions"]
        and not _guild_daily_trackable(db, character["id"], achievement_id)
    ):
        raise ValueError("Unknown or unqualified tracked achievement")
    if enabled and achievement_id in state["completed"]:
        raise ValueError("Completed achievement cannot be tracked")
    tracked = set(state["tracking"])
    if enabled:
        tracked.add(achievement_id)
    else:
        tracked.discard(achievement_id)
    if len(tracked) > 255:
        raise ValueError("Native tracking limit reached")
    state["tracking"] = sorted(tracked)
    storage.store(db, character["id"], state)
    import struct

    return [(13371, struct.pack(">qiB", character["id"], achievement_id, enabled))]


def decode_tracking(body):
    """Native cnI13175: signed32 definition and one canonical boolean byte."""
    import struct

    if not isinstance(body, bytes) or len(body) != 5:
        raise ValueError("Tracking request requires exactly five bytes")
    identity, enabled = struct.unpack(">iB", body)
    if identity <= 0 or enabled not in (0, 1):
        raise ValueError("Invalid native tracking request")
    return identity, bool(enabled)


def notification_batches(db, character):
    _owner(db, character)
    return [
        {
            "key": row["event_key"],
            "packets": [
                (packet["opcode"], bytes.fromhex(packet["payload_hex"]))
                for packet in row["packets"]
            ],
        }
        for row in storage.pending_notifications(db, character["id"])
    ]


def acknowledge_notifications(db, character, keys):
    """Server-only acknowledgement AFTER successful socket publication."""
    _owner(db, character)
    if not isinstance(keys, (list, tuple)) or any(
        not isinstance(key, str) for key in keys
    ):
        raise ValueError("Invalid notification acknowledgements")
    for key in keys:
        storage.mark_notifications_delivered(db, character["id"], key)


def bootstrap(db, character):
    """Capture section and covered outbox keys under the same owner lock.

    Caller sends the complete native character bootstrap, including inventory,
    then acknowledges ONLY these captured keys. Snapshot creation never acks.
    An event arriving later retains its own pending notification batch.
    """
    _owner(db, character)
    section = snapshot(db, character["id"])
    keys = [
        row["event_key"] for row in storage.pending_notifications(db, character["id"])
    ]
    return {"section": section, "covered_notifications": keys}


def tracking_request(store, account_id, generation, character_id, body):
    """Apply native tracking only to the currently leased owned character."""
    identity, enabled = decode_tracking(body)
    with store.connection() as db:
        store.lock_character(db, account_id, generation, character_id)
        character = store.character(account_id, character_id, db)
        return track(db, character, identity, enabled)


def project_section(progress, authority, *, db, character_id=None):
    """Serialize an owned read snapshot without locks, grants or state writes.

    Every owned entity refresh needs the current journal, not just map entry.
    The containing character SELECT supplies progress and fallback authority
    from the same database statement snapshot.
    """
    if progress is None:
        from wakfu_server.maps.dungeon_achievement_authority import (
            queries_from_snapshot,
        )

        queries_from_snapshot(authority)
        state = {
            "variables": {},
            "tracking": [],
            "recent": [],
            "completion_dates": {},
            **authority,
        }
    else:
        state = dict(progress)
    storage._state(state)
    state["running"] = sorted(
        (set(state["running"]) | set(catalog.load(db)["definitions"]))
        - set(state["completed"])
    )
    if "active" in state:
        state["active"] = sorted(set(state["active"]) | set(state["running"]))
    dates = {}
    if character_id is not None and set(state["running"] + state["completed"]) & {
        1389,
        1390,
        1391,
    }:
        from wakfu_server.guild_daily_quests import activation_dates

        dates = activation_dates(db, character_id)
    if character_id is not None and state["running"]:
        # Recurring missions need their activation timestamp in every owned
        # character projection, not only the explicit journal snapshot. The
        # native client uses it to decide whether a mission is still running.
        from wakfu_server.objectives.environmental_recurring_storage import (
            activation_dates as recurring_activation_dates,
        )

        dates.update(recurring_activation_dates(db, character_id))
    return _journal_section(db, state, dates, character_id)


def _guild_daily_trackable(db, character_id, identity):
    from wakfu_server.guild_daily_quests import trackable

    return trackable(db, character_id, identity)
