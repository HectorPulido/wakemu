"""Installed Spring journal stages over authenticated wins and received loot."""

from copy import deepcopy
import struct

from wakfu_server.maps import transport_criteria

from . import (
    conversation,
    lifecycle,
    mission_progress,
    recurring_missions,
    recurring_turnin,
    storage,
    wire,
)


CALENDAR = "(IsAfter(17,02,2026,10,00,00) and IsBefore(10,03,2026,10,00,00))"
WINDOW = f"GetRealLevel() >= 10 and {CALENDAR}"
CULT = frozenset({2876, 2877, 2878, 2879})
GOBBALL = frozenset({2869})
LARVAE = frozenset({123, 124, 125, 735, 785, 2157})
KILLS = {
    1710: (3243, 382, 10, CULT),
    3101: (6481, 548, 20, GOBBALL),
    3102: (6482, 547, 10, CULT),
}
DAILIES = (3101, 3102)
INGREDIENTS = {18020: (3302, CULT), 18021: (3321, LARVAE)}
FIRECRACKER = 18022
DEFINITION_HASHES = {
    1710: "02ce883765e93094f90184d5fdef74a6e59d6f1d986503599bd212a5deba0be1",
    1711: "493422518c49a32117b57c8090ef9b1494bf0fb852fbeae791a1a2a1928a534e",
    1712: "2aaeb759ae6ba5d8fd1f482a8b9cf00acd3895a1a12ea31be06668ce6df39daf",
    1713: "2a112ff49b9dff940d5c960ceb37e040815ddc41f9d044da7dc29d7d058bf3c4",
    1714: "f1ff53aef1ee66219261ba32b08e75d4962f6451ddae1ce706c5ebe63c5db1bb",
    1727: "cb081c8d222d79b8eee3100bef9f8f194fe81c04e5ae4d6b85fcb8c8a99fbf16",
    1728: "35923ee3d095a03d2da92332b26c0912c90faaa95809fe74e57a28d63eb5cf34",
    3101: "9e985022a562c45ac3ab4f6bae704f1886876e0e438d6d6427bf7b41f7efbf0d",
    3102: "421a4c17e1c97ebe5679db9a6fcb9e6939781755a491c17760ea213a87c1d346",
}


def in_window(character, now_ms):
    return transport_criteria.evaluate(WINDOW, character, now_ms=now_ms)


def available(character, now_ms):
    return character.get("instance_id") == 0 and in_window(character, now_ms)


def definitions(db):
    rows = lifecycle._native(db, DEFINITION_HASHES)
    return (
        rows
        if {identity: conversation._digest(row) for identity, row in rows.items()}
        == DEFINITION_HASHES
        else None
    )


def _activate(state, definition):
    quest = definition["d"]
    state["running"] = sorted({*state["running"], quest})
    mission_progress.auto_track(state, quest)
    mission_progress.seed_counters(state, definition)


def start(db, character, state, definition, now_ms, *, source):
    quest = definition["d"]
    if quest in state["running"] or quest in state["completed"]:
        return state, []
    if not storage.record_event(
        db,
        character["id"],
        f"spring:accepted:{quest}",
        {
            "kind": "spring_admission",
            "quest": quest,
            "source": source,
            "time_ms": now_ms,
        },
    ):
        raise ValueError("Spring admission receipt lacks its journal")
    after = deepcopy(state)
    _activate(after, definition)
    storage.store(db, character["id"], after)
    return after, wire.changes(
        character["id"], state, after, [], [], now_ms, definitions={quest: definition}
    )


def ready(db, store, character):
    now_ms = int(store.now().timestamp() * 1000)
    if character.get("map_id") != 527 or not available(character, now_ms):
        return []
    rows = definitions(db)
    if rows is None:
        return []
    state = storage.load_locked(db, character["id"])
    _, packets = start(db, character, state, rows[1710], now_ms, source="Astrub ready")
    return packets


def _daily_index(definition, now_ms):
    return (now_ms - definition["cjT"]) // (definition["cjU"] * 1000)


def daily_offer(db, character, state, definition, now_ms):
    quest = definition["d"]
    if quest not in DAILIES or not available(character, now_ms):
        return None
    cycle = _daily_index(definition, now_ms)
    prior = recurring_turnin._last(db, character["id"], quest)
    if prior is not None:
        return cycle if prior["cycle_index"] < cycle else None
    return cycle if quest not in {*state["running"], *state["completed"]} else None


def accept_daily(db, character, state, definition, now_ms, offered_cycle):
    if (
        type(offered_cycle) is not int
        or daily_offer(db, character, state, definition, now_ms) != offered_cycle
    ):
        return []
    quest, owner = definition["d"], character["id"]
    if not storage.record_event(
        db,
        owner,
        f"spring:accepted:{quest}:{offered_cycle}",
        {
            "kind": "spring_daily_admission",
            "quest": quest,
            "cycle": offered_cycle,
            "time_ms": now_ms,
        },
    ):
        return []
    baseline = recurring_missions.reset(state, definition)
    baseline["variables"].pop(str(KILLS[quest][1]), None)
    baseline["recent"] = [row for row in baseline["recent"] if row["id"] != quest]
    after = deepcopy(baseline)
    _activate(after, definition)
    db.execute(
        "INSERT INTO character_recurring_mission_cycles"
        "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES (%s,%s,%s,%s)",
        (owner, quest, offered_cycle, now_ms),
    )
    storage.store(db, owner, after)
    reset = (13205, struct.pack(">qi", owner, quest))
    return [
        reset,
        *wire.changes(
            owner,
            baseline,
            after,
            [],
            [],
            now_ms,
            definitions={quest: definition},
            already_reset=(quest,),
        ),
    ]


def _accepted_at(db, owner, quest, cycle=None):
    event_key = f"spring:accepted:{quest}"
    if cycle is not None:
        event_key += f":{cycle}"
    row = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (owner, event_key),
    ).fetchone()
    return None if row is None else row["payload"]["time_ms"]


def _persist(
    db, store, character, before, after, rewards, objectives, completed, now_ms
):
    from .service import drain_rewards

    for quest, cycle, reward in rewards:
        storage.claim_reward(db, character["id"], quest, cycle, reward["d"], reward)
    storage.store(db, character["id"], after)
    packets = wire.changes(
        character["id"], before, after, objectives, completed, now_ms
    )
    if completed:
        packets.extend(drain_rewards(db, store, character))
    return packets


def settle_combat(db, store, character, event, prior):
    """Consume only a fresh ordinary winner event and its actual delivered loot."""
    if character["map_id"] not in (527, 546):
        return []
    now_ms = int(store.now().timestamp() * 1000)
    original = dict(event["original_monsters"])
    running = set(prior["running"])
    if (
        not available(character, now_ms)
        or not running.intersection({*KILLS, 1727})
        or not set(original.values()).intersection(CULT | GOBBALL | LARVAE)
    ):
        return []
    fight_id, owner = event["fight_id"], character["id"]
    fight = db.execute(
        "SELECT created_at FROM combat_fights WHERE id=%s AND status='finished' AND fight_kind='pve'",
        (fight_id,),
    ).fetchone()
    if fight is None:
        return []
    started = int(fight["created_at"].timestamp() * 1000)
    if started > now_ms or not available(character, started):
        return []
    rows = definitions(db)
    if rows is None:
        return []
    before = storage.load_locked(db, owner)
    after = deepcopy(before)
    rewards, objectives, completed, awards = [], [], [], []

    def credit(quest, objective, cycle):
        nonlocal after
        after, intents, new, done = mission_progress.advance_objective(
            after,
            rows[quest],
            objective,
            character=character,
            store=store,
            now_ms=now_ms,
        )
        rewards.extend((identity, cycle, reward) for identity, reward in intents)
        objectives.extend(new)
        completed.extend(done)

    for quest, (objective, variable, threshold, breeds) in KILLS.items():
        if quest not in running or quest not in after["running"]:
            continue
        count = sum(breed in breeds for breed in original.values())
        if not count or (quest == 3101 and character["map_id"] != 527):
            continue
        cycle = None
        if quest in DAILIES:
            cycle = recurring_turnin._last(db, owner, quest)
            if (
                cycle is None
                or cycle["completed_at_ms"] is not None
                or cycle["cycle_index"] != _daily_index(rows[quest], now_ms)
            ):
                continue
        accepted = _accepted_at(
            db, owner, quest, cycle["cycle_index"] if cycle else None
        )
        if accepted is None or started < accepted:
            continue
        key = str(variable)
        after["variables"][key] = min(threshold, after["variables"].get(key, 0) + count)
        awards.append([quest, count])
        if after["variables"][key] >= threshold:
            credit(
                quest, objective, f"cycle:{cycle['cycle_index']}" if cycle else "once"
            )
            if cycle:
                db.execute(
                    "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
                    "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s AND completed_at_ms IS NULL",
                    (now_ms, owner, quest, cycle["cycle_index"]),
                )
    if 1727 in running and 1727 in after["running"]:
        accepted = _accepted_at(db, owner, 1727)
        if accepted is not None and started >= accepted:
            deliveries = db.execute(
                "SELECT item_reference,defeated_actor_id FROM fight_drop_delivery_receipts "
                "WHERE fight_id=%s AND character_id=%s AND item_reference=ANY(%s) "
                "AND inventory_quantity>0 ORDER BY item_reference,defeated_actor_id",
                (fight_id, owner, list(INGREDIENTS)),
            ).fetchall()
            for row in deliveries:
                reference, actor = row["item_reference"], row["defeated_actor_id"]
                objective, breeds = INGREDIENTS[reference]
                if (
                    original.get(actor) in breeds
                    and objective not in after["objectives"]
                ):
                    credit(1727, objective, "once")
                    awards.append([1727, reference, actor])
    if not awards:
        return []
    if not storage.record_event(
        db,
        owner,
        f"spring:fight:{fight_id}",
        {"kind": "spring_original_fight", "fight_id": fight_id, "awards": awards},
    ):
        raise ValueError("Spring fight receipt lacks fresh combat settlement")
    packets = _persist(
        db, store, character, before, after, rewards, objectives, completed, now_ms
    )
    for earlier, successor in ((1710, 1711), (1727, 1728)):
        if earlier in completed:
            _, updates = start(
                db,
                character,
                storage.load_locked(db, owner),
                rows[successor],
                now_ms,
                source=f"quest:{earlier}",
            )
            packets.extend(updates)
    return packets


def donalangelo(db, store, character, state, rows, quest, now_ms):
    """Complete the authenticated offered seasonal reply and pay its true cost."""
    from wakfu_server import quest_inventory
    from wakfu_server.native_generic_rewards import _payment

    objective, successor = {1713: (3247, 1727), 1728: (3303, 1714)}[quest]
    prerequisite = 1712 if quest == 1713 else 1727
    if (
        not available(character, now_ms)
        or character["map_id"] != 546
        or prerequisite not in state["completed"]
        or quest not in state["running"]
    ):
        raise ValueError("Donalangelo's seasonal quest is unavailable")
    if quest == 1728 and not {3302, 3321} <= set(state["objectives"]):
        raise ValueError(
            "Earn the actual tube and powder from their original monsters first"
        )
    after, intents, objectives, completed = mission_progress.advance_objective(
        state, rows[quest], objective, character=character, store=store, now_ms=now_ms
    )
    if not objectives:
        return []
    packets = []
    granted = None
    if quest == 1728:
        for reference in INGREDIENTS:
            character, paid, _ = _payment(
                db, store, character, {"group_cod": reference, "group_coe": 1}
            )
            packets.extend(paid)
        if not quest_inventory.quantity(character, (FIRECRACKER,)):
            packets.append(
                quest_inventory.grant(db, character["id"], FIRECRACKER, 1)[
                    "quest_packet"
                ]
            )
            granted = FIRECRACKER
    if not storage.record_event(
        db,
        character["id"],
        f"spring:donalangelo:{quest}",
        {
            "kind": "spring_donalangelo_reply",
            "quest": quest,
            "objective": objective,
            "source": [546, 2542, 346, 6084 if quest == 1713 else 6085],
            "items": list(INGREDIENTS) if quest == 1728 else [],
            "granted": granted,
        },
    ):
        raise ValueError("Donalangelo's reply receipt lacks its quest transition")
    packets.extend(
        _persist(
            db,
            store,
            character,
            state,
            after,
            [(identity, "once", row) for identity, row in intents],
            objectives,
            completed,
            now_ms,
        )
    )
    _, updates = start(
        db,
        character,
        storage.load_locked(db, character["id"]),
        rows[successor],
        now_ms,
        source=f"quest:{quest}",
    )
    return packets + updates
