"""Seasonal Bestial introduction and cuisine on its original 2025 calendar."""

import struct
from copy import deepcopy

from wakfu_server.combat_system_conditions import (
    boolean_system_configuration,
    fresh_system_configuration,
)
from types import SimpleNamespace

from . import bestial_hunts, mission_progress, recurring_missions, storage, wire
from .recurring_turnin import _last

INTRO, DAILY = 5511, 5512
INTRO_STEPS = (11399, 11401, 11402, 11403, 11404)
DAILY_STEPS = (11400, 11412, 11413, 11407)
TABLE = 35247
# This server-authored recipe is distinct from the unretained native recipes.
MEAT, MEAT_COST, DISH = 32580, 10, 32581
COUNTERS = (808, 810, 809, 811)
REWARDS = {
    INTRO: ((10289, 5, [MEAT, 30]), (10335, 17, [2000])),
    DAILY: ((10288, 5, [MEAT, 20]), (10334, 17, [2000])),
}


def enabled(db, character, now_ms):
    if (
        character is None
        or character.get("level", 0) < 10
        or (
            bestial_hunts.selected(now_ms) is None
            or boolean_system_configuration(
                SimpleNamespace(
                    native_system_configuration=fresh_system_configuration()
                ),
                "beta.mode",
            )
        )
    ):
        return None
    return bestial_hunts._publication(db)


def definition(db, identity, revision):
    row = db.execute(
        "SELECT data->'native' AS definition FROM native_quest_metadata_definitions "
        "WHERE revision=%s AND definition_id=%s",
        (revision, identity),
    ).fetchone()
    native = row["definition"] if row is not None else {}
    steps = INTRO_STEPS if identity == INTRO else DAILY_STEPS
    anchor = (
        (0, 0) if identity == INTRO else (bestial_hunts.ANCHOR, bestial_hunts.PERIOD)
    )
    criterion = f"GetRealLevel() >= 10 and {bestial_hunts.WINDOW}"
    if identity == INTRO:
        criterion += '\r\nand not GetBooleanSystemConfiguration("beta.mode")'
    objectives = native.get("cjJ", ())
    if (
        native.get("d") != identity
        or native.get("native_class") != "aJM"
        or native.get("cjG") != 944
        or native.get("aqb") is not False
        or native.get("cjI") != criterion
        or (native.get("cjT"), native.get("cjU")) != anchor
        or tuple(row["d"] for row in objectives) != steps
        or tuple((row["d"], row["aeV"], row["ckl"]) for row in native.get("cjK", ()))
        != REWARDS[identity]
        or (
            identity == DAILY
            and (
                len(objectives[2]["ckf"]) != 1
                or objectives[2]["ckf"][0]["d"] != 804
                or tuple(objectives[2]["ckf"][0]["ckn"]) != COUNTERS
            )
        )
    ):
        raise ValueError("The installed Bestial cuisine definition changed")
    return native


def _publish(
    db,
    store,
    character,
    native,
    before,
    after,
    now_ms,
    *,
    objectives=(),
    completed=(),
    claims=(),
    cycle=None,
):
    from .service import drain_rewards

    owner, identity = character["id"], native["d"]
    reward_cycle = "once" if cycle is None else f"cycle:{cycle}"
    for _, reward in claims:
        if not storage.claim_reward(
            db, owner, identity, reward_cycle, reward["d"], reward
        ):
            raise ValueError("Bestial reward receipt already exists without completion")
    if (
        completed
        and cycle is not None
        and db.execute(
            "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
            "WHERE character_id=%s AND definition_id=%s AND cycle_index=%s AND completed_at_ms IS NULL",
            (now_ms, owner, identity, cycle),
        ).rowcount
        != 1
    ):
        raise ValueError("Bestial cuisine lost its accepted cycle")
    storage.store(db, owner, after)
    return wire.changes(
        owner,
        before,
        after,
        list(objectives),
        list(completed),
        now_ms,
        definitions={identity: native},
    ) + (drain_rewards(db, store, character) if claims else [])


def accepting_cuisine(db, store, character, native, now_ms, cycle):
    """Open the daily only together with the explicit seasonal hunt choice."""
    owner = character["id"]
    before = storage.load_locked(db, owner)
    if 11403 not in before["objectives"]:
        raise ValueError("Finish Pascal Liko's introduction first")
    previous = _last(db, owner, DAILY)
    previous_cycle = None if previous is None else previous["cycle_index"]
    if previous_cycle == cycle:
        return []

    # The generic cycle calculator excludes counter-bearing objectives. This
    # cycle-only projection leaves original objectives intact for progress.
    timing_projection = dict(native, cjJ=[dict(obj, ckf=[]) for obj in native["cjJ"]])
    after, validated_cycle, accepted = recurring_missions.begin(
        before,
        timing_projection,
        now_ms=now_ms,
        previous_cycle=previous_cycle,
        policy=bestial_hunts.CYCLE_POLICY,
    )
    if validated_cycle != cycle or not accepted:
        raise ValueError("Invalid Bestial cuisine cycle")
    for counter in COUNTERS:
        after["variables"][str(counter)] = 0
    db.execute(
        "INSERT INTO character_recurring_mission_cycles "
        "(character_id,definition_id,cycle_index,accepted_at_ms) VALUES (%s,%s,%s,%s)",
        (owner, DAILY, cycle, now_ms),
    )
    reset_packets = []
    if previous_cycle is not None:
        reset_packets = [(13205, struct.pack(">qi", owner, DAILY))]
        before = recurring_missions.reset(before, native)
    return reset_packets + _publish(db, store, character, native, before, after, now_ms)


def introduce(db, store, character, native, now_ms, *, source):
    """Open the introductory journal from the first matching Yeast dialogue."""
    owner = character["id"]
    before = storage.load_locked(db, owner)
    if INTRO in (*before["running"], *before["completed"]):
        return []
    after = deepcopy(before)
    after["running"] = sorted((*after["running"], INTRO))
    mission_progress.auto_track(after, INTRO)
    if not storage.record_event(
        db,
        owner,
        "local-bestial-cuisine:5511:accept",
        source,
    ):
        raise ValueError("Bestial introduction receipt has no active quest")
    return _publish(db, store, character, native, before, after, now_ms)


def advance(
    db, store, character, native, objective, now_ms, *, source, cycle=None, counter=None
):
    """Use the regular quest state, source receipt, and reward outbox."""
    owner, identity = character["id"], native["d"]
    before = storage.load_locked(db, owner)
    if objective in before["objectives"]:
        return []
    if identity == DAILY:
        if (
            bestial_hunts.selected(now_ms) is None
            or cycle != bestial_hunts.selected(now_ms)[1]
        ):
            return []
        period = _last(db, owner, DAILY)
        if (
            period is None
            or period["cycle_index"] != cycle
            or period["completed_at_ms"] is not None
        ):
            return []
    baseline = before
    if objective == 11413:
        if counter != COUNTERS[0] or any(
            baseline["variables"].get(str(key), 0) != 0 for key in COUNTERS
        ):
            raise ValueError("A newly crafted Bestial dish is required")
        baseline = deepcopy(baseline)
        baseline["variables"][str(counter)] = 1
    after, claims, objectives, completed = mission_progress.advance_objective(
        baseline,
        native,
        objective,
        character=character,
        store=store,
        now_ms=now_ms,
    )
    if not objectives:
        return []
    if not storage.record_event(
        db,
        owner,
        f"local-bestial-cuisine:{identity}:{cycle}:{objective}",
        dict(source, definition_id=identity, objective_id=objective, cycle=cycle),
    ):
        raise ValueError("Bestial objective receipt already exists without progress")
    return _publish(
        db,
        store,
        character,
        native,
        before,
        after,
        now_ms,
        objectives=objectives,
        completed=completed,
        claims=claims,
        cycle=cycle,
    )


def hunt_completed(db, store, character, now_ms, revision, cycle, fight_id):
    """Advance the already-accepted cuisine only from its cohort's won hunt."""
    return advance(
        db,
        store,
        character,
        definition(db, DAILY, revision),
        11400,
        now_ms,
        cycle=cycle,
        source=dict(kind="bestial_hunt_victory", fight_id=fight_id),
    )


def _require_workshop(character):
    from wakfu_server.craft_station import resolve_current

    if (character["map_id"], character["instance_id"]) != (527, 0):
        raise ValueError("Approach the Bestial workshop in Astrub")
    table = resolve_current(character, TABLE)
    if (
        table["definition_id"] != 195
        or table["profession_id"] != 76
        or table["position"] != (27, -35, 4)
    ):
        raise ValueError("The installed Bestial workshop changed")


def make_meatballs(db, store, character, now_ms):
    """Pay the local recipe at the exact physical native workshop, atomically."""
    from wakfu_server.native_generic_rewards import _payment
    from . import rewards

    revision = enabled(db, character, now_ms)
    if revision is None:
        raise ValueError("The Bestial workshop is closed outside its 2025 season")
    _require_workshop(character)
    _, cycle = bestial_hunts.selected(now_ms)
    daily = definition(db, DAILY, revision)
    state = storage.load_locked(db, character["id"])
    previous = _last(db, character["id"], DAILY)
    if (
        previous is None
        or previous["cycle_index"] != cycle
        or previous["completed_at_ms"] is not None
        or DAILY not in state["running"]
        or 11412 not in state["objectives"]
        or 11413 in state["objectives"]
    ):
        raise ValueError("Show Pascal the daily hunt's meat before preparing the dish")
    updated, packets, payment = _payment(
        db,
        store,
        character,
        {"group_cod": MEAT, "group_coe": MEAT_COST},
    )
    packets.extend(
        rewards.grant(
            db,
            store,
            updated,
            dict(
                aeV=5,
                ckl=[DISH, 1],
                ckk=False,
                native_class="aJP",
            ),
        )
    )
    packets.extend(
        advance(
            db,
            store,
            updated,
            daily,
            11413,
            now_ms,
            cycle=cycle,
            counter=COUNTERS[0],
            source=dict(
                kind="local_bestial_meatballs_v1",
                object_id=TABLE,
                input_reference=MEAT,
                output_reference=DISH,
                payment=payment,
            ),
        )
    )
    return packets
