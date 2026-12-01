"""Seasonal Bell King objectives from Etnop finals and committed chocolate use."""

from copy import deepcopy
from uuid import uuid4

from . import lifecycle, mission_progress, rewards, storage, wire
from .conversation import _digest


QUEST, DAILY_OBJECTIVE, REQUIRED_DAILIES = 2610, 5176, 7
DEFINITION_HASH = "858b996257821913581400318d233f8d3090699319f5339968b024cc8b25f193"
# Item reference: (native objective, variable, quantity, applied state).
CHOCOLATES = {
    19313: (6968, "560", 10, None),
    11376: (6969, "561", 2, 1209),
    11377: (6970, "562", 2, 1210),
    11379: (6971, "563", 2, 1217),
    11380: (6972, "564", 2, 1213),
}
# Two earned sets provide enough stock even after the separate Wodent
# challenge closes. The three original Wodent breeds retain their normal loot.
FAIR_PRIZE = ((11376, 1), (11377, 1), (11379, 1), (11380, 1), (19313, 5))


def _definition(db):
    definition = lifecycle._native(db, (QUEST,)).get(QUEST)
    if _digest(definition) != DEFINITION_HASH:
        raise ValueError("The installed Bell King definition changed")
    return definition


def _earned_cycles(db, owner):
    from . import local_etnop_daily as daily

    rows = db.execute(
        "SELECT r.cycle_index,a.payload AS admission,v.payload AS victory "
        "FROM character_recurring_mission_cycles r "
        "JOIN character_achievement_events a ON a.character_id=r.character_id "
        "AND a.event_key='etnop-daily:'||r.cycle_index||':accept' "
        "JOIN character_achievement_events v ON v.character_id=r.character_id "
        "AND v.event_key='etnop-daily:'||r.cycle_index||':final' "
        "WHERE r.character_id=%s AND r.definition_id=%s "
        "AND r.completed_at_ms>=r.accepted_at_ms ORDER BY r.cycle_index",
        (owner, daily.DAILY),
    ).fetchall()
    fights, cycles = set(), []
    for row in rows:
        final = row["victory"]
        if row["admission"] != daily._acceptance_fact(owner) or (
            final.get("kind") != daily.POLICY
            or type(final.get("fight_id")) is not int
            or final["fight_id"] <= 0
            or final["fight_id"] in fights
        ):
            raise ValueError("Invalid Fleaster daily completion authority")
        fights.add(final["fight_id"])
        cycles.append(row["cycle_index"])
    return cycles


def _earned_uses(db, owner):
    rows = db.execute(
        "SELECT (payload->>'item_reference')::int AS reference,count(*) AS quantity "
        "FROM character_achievement_events WHERE character_id=%s "
        "AND starts_with(event_key,'fleaster-chocolate-use:') "
        "AND payload->>'kind'='owned_fleaster_chocolate_consumption_v1' "
        "GROUP BY 1",
        (owner,),
    ).fetchall()
    return {row["reference"]: row["quantity"] for row in rows}


def _prizes(db, owner, daily_id, cycles):
    """The first two actual Etnop wins earn a distinct local fair prize each."""
    for cycle in cycles[:2]:
        for item, quantity in FAIR_PRIZE:
            storage.enqueue_reward(
                db,
                owner,
                daily_id,
                f"local-fleaster-prize:{cycle}",
                f"chocolate:{item}",
                {"aeV": 5, "ckl": [item, quantity]},
            )


def _progress(before, definition, daily_count, uses, now_ms):
    after = deepcopy(before)
    if QUEST in after["completed"]:
        return after, [], []
    if QUEST not in after["running"]:
        after["running"] = sorted((*after["running"], QUEST))
        mission_progress.seed_counters(after, definition)
    lifecycle.retain_activation(after)

    earned = {DAILY_OBJECTIVE} if daily_count >= REQUIRED_DAILIES else set()
    for reference, (objective, variable, threshold, _) in CHOCOLATES.items():
        count = uses.get(reference, 0)
        if count:
            after["variables"][variable] = max(
                after["variables"].get(variable, 0), count
            )
        if count >= threshold:
            earned.add(objective)
    objectives = sorted(earned - set(after["objectives"]))
    after["objectives"] = sorted(set(after["objectives"]) | earned)
    completed = []
    if len(earned) == len(definition["cjJ"]):
        after["running"].remove(QUEST)
        after["completed"] = sorted((*after["completed"], QUEST))
        after["tracking"] = [
            identity for identity in after["tracking"] if identity != QUEST
        ]
        after["completion_dates"][str(QUEST)] = now_ms
        after["recent"] = (after["recent"] + [dict(id=QUEST, date_ms=now_ms)])[-255:]
        completed.append(QUEST)
    return after, objectives, completed


def _settle(db, character, definition, before, cycles, uses, now_ms):
    owner = character["id"]
    after, objectives, completed = _progress(
        before, definition, len(cycles), uses, now_ms
    )
    if after == before:
        return [], False
    if completed:
        for reward in definition["cjK"]:
            rewards.validate(reward)
            if not storage.claim_reward(db, owner, QUEST, "once", reward["d"], reward):
                raise ValueError("Bell King title already claimed before completion")
    storage.store(db, owner, after)
    packets = wire.changes(
        owner,
        before,
        after,
        objectives,
        completed,
        now_ms,
        definitions={QUEST: definition},
    )
    return packets, bool(completed)


def after_daily(db, character, *, now_ms):
    """Called after the actual qualified Etnop cycle and its native claims."""
    from . import local_etnop_daily as daily

    owner = character["id"]
    cycles = _earned_cycles(db, owner)
    if not cycles:
        return []
    definition = _definition(db)
    _prizes(db, owner, daily.DAILY, cycles)
    packets, _ = _settle(
        db,
        character,
        definition,
        storage.load_locked(db, owner),
        cycles,
        _earned_uses(db, owner),
        now_ms,
    )
    return packets


def _valid_plan(reference, plan):
    state = CHOCOLATES[reference][3]
    states = [(row["state_id"], row["level"]) for row in plan["states"]]
    if state is None:
        return not states and (plan.get("heal") or {}).get("values") == [10, 2, 4]
    return states == [(state, 25)] and plan.get("heal") is None


def consume(db, store, character, item, plan):
    """Credit an already debited original self-use in the same locked transaction."""
    reference = item["reference"]
    if reference not in CHOCOLATES:
        return []
    from . import local_etnop_daily as daily

    now_ms = int(store.now().timestamp() * 1000)
    if not daily._eligible(db, store, character, now_ms):
        return []
    owner = character["id"]
    cycles = _earned_cycles(db, owner)
    if not cycles:
        return []
    before = storage.load_locked(db, owner)
    if QUEST in before["completed"]:
        return []
    definition = _definition(db)
    uses = _earned_uses(db, owner)
    if uses.get(reference, 0) >= CHOCOLATES[reference][2]:
        return []
    if not _valid_plan(reference, plan):
        raise ValueError("Fleaster chocolate lost its native consumption plan")
    if not storage.record_event(
        db,
        owner,
        "fleaster-chocolate-use:" + uuid4().hex,
        dict(
            kind="owned_fleaster_chocolate_consumption_v1",
            item_reference=reference,
            item_uid=item["uid"],
        ),
    ):
        raise ValueError("Duplicate Fleaster chocolate consumption identity")
    uses[reference] = uses.get(reference, 0) + 1
    packets, completed = _settle(
        db, character, definition, before, cycles, uses, now_ms
    )
    if completed:
        from .service import drain_rewards

        packets.extend(drain_rewards(db, store, character))
    return packets
