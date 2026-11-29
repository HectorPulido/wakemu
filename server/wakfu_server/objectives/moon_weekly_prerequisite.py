"""Bridge the earned native level-171 weekly hunt into Zinit's Moon objective."""
from collections import defaultdict

from wakfu_server.achievements import storage

WEEKLY = 3772
WEEKLY_OBJECTIVE = 7780
STORY = 3572
OBJECTIVE = 7309
MINIMUM_LEVEL = 171
DISTINCT_REQUIRED = 4

# Exact native tier routes, including both legitimate non-Moon choices in 7780.
DUNGEON_BOSSES = {104: 3865, 106: 3864, 109: 3866, 110: 3971, 155: 5046, 158: 5131}
BOSS_VARIABLES = {3864: 663, 3865: 664, 3866: 665, 3971: 662, 5046: 711, 5131: 717}


def project_progress(state, bosses=()):
    """Populate the six journal flags and return the eligible distinct count."""
    credited = set(bosses).intersection(BOSS_VARIABLES)
    for boss, variable in BOSS_VARIABLES.items():
        state["variables"][str(variable)] = int(boss in credited)
    return len(credited)


def pending(state):
    return STORY in state["running"] and OBJECTIVE not in state["objectives"]


def route_targets(db, definition_id, defeated, *, fight_id):
    """Qualify original boss identity and the actual native dungeon level band."""
    boss = DUNGEON_BOSSES.get(definition_id)
    if boss not in defeated:
        return set()
    from wakfu_server import dungeon_difficulty

    native = dungeon_difficulty.definition(db, definition_id)
    level = native["native_level"]
    if level != MINIMUM_LEVEL or dungeon_difficulty.ceiling_band(level) != 185:
        return set()
    if native.get("forced_competitive"):
        row = db.execute(
            "SELECT snapshot FROM dungeon_encounter_difficulties WHERE fight_id=%s",
            (fight_id,),
        ).fetchone()
        snapshot = row["snapshot"] if row is not None else {}
        if (
            snapshot.get("competitive") is not True
            or snapshot.get("competitive_max_level") != 185
        ):
            return set()
    return {boss}


def active_bosses(db, character_id, period):
    """Read qualified victories for one accepted owner's current cycle."""
    rows = db.execute(
        "SELECT v.boss_reference,i.definition_id FROM recurring_hunter_victories v "
        "JOIN dungeon_room_encounters r ON r.fight_id=v.fight_id "
        "JOIN dungeon_instances i ON i.instance_id=r.instance_id "
        "LEFT JOIN dungeon_encounter_difficulties mode ON mode.fight_id=v.fight_id "
        "WHERE v.character_id=%s AND v.definition_id=%s AND v.period_index=%s "
        "AND r.status='victory' AND r.result->>'completed'='true' "
        "AND (i.definition_id<>155 OR (mode.snapshot->>'competitive'='true' "
        "AND mode.snapshot->>'competitive_max_level'='185'))",
        (character_id, WEEKLY, period),
    ).fetchall()
    return {
        row["boss_reference"]
        for row in rows
        if DUNGEON_BOSSES.get(row["definition_id"]) == row["boss_reference"]
    }


def completed_cycle(rows):
    """Return one completed eligible cycle backed by four different route receipts."""
    by_cycle = defaultdict(set)
    for row in rows:
        if DUNGEON_BOSSES.get(row["definition_id"]) == row["boss_reference"]:
            by_cycle[row["period_index"]].add(row["boss_reference"])
    return max(
        (
            cycle
            for cycle, bosses in by_cycle.items()
            if len(bosses) >= DISTINCT_REQUIRED
        ),
        default=None,
    )


def reconcile(db, store, character):
    """Read legitimate completed weekly history without changing its own cycle."""
    state = storage.load_locked(db, character["id"])
    if not pending(state):
        return []

    rows = db.execute(
        "SELECT a.period_index,v.boss_reference,i.definition_id "
        "FROM recurring_hunter_acceptances a "
        "JOIN recurring_hunter_contracts c USING(definition_id,version) "
        "JOIN recurring_hunter_victories v USING(character_id,definition_id,period_index,version) "
        "JOIN character_achievement_events o "
        "ON o.character_id=a.character_id AND o.event_key=a.acceptance_event_key "
        "JOIN character_achievement_events e "
        "ON e.character_id=v.character_id AND e.event_key=v.source_event_key "
        "JOIN dungeon_room_encounters r ON r.fight_id=v.fight_id "
        "JOIN dungeon_instances i ON i.instance_id=r.instance_id "
        "JOIN combat_fight_participants p "
        "ON p.fight_id=v.fight_id AND p.character_id=a.character_id AND p.account_id=a.account_id "
        "LEFT JOIN dungeon_encounter_difficulties mode ON mode.fight_id=v.fight_id "
        "WHERE a.character_id=%s AND a.account_id=%s AND a.definition_id=%s "
        "AND c.objective_id=%s AND c.minimum_level=%s AND c.required_distinct=%s "
        "AND c.period_ms=604800000 AND a.real_level>=c.minimum_level "
        "AND o.payload->>'kind'='native_recurring_acceptance' "
        "AND o.payload->>'definition_id'=a.definition_id::text "
        "AND a.completed_at_ms>=a.accepted_at_ms "
        "AND v.occurred_at_ms BETWEEN a.accepted_at_ms AND a.completed_at_ms "
        "AND v.occurred_at_ms>=c.anchor_ms+a.period_index*c.period_ms "
        "AND v.occurred_at_ms<c.anchor_ms+(a.period_index+1)*c.period_ms "
        "AND r.status='victory' AND r.result->>'completed'='true' "
        "AND (i.definition_id<>155 OR (mode.snapshot->>'competitive'='true' "
        "AND mode.snapshot->>'competitive_max_level'='185')) "
        "AND e.payload->>'fight_id'=v.fight_id::text "
        "AND e.payload->>'completed_dungeon_id'=i.definition_id::text "
        "AND e.payload->'original_breeds' @> jsonb_build_array(v.boss_reference)",
        (
            character["id"],
            character["account_id"],
            WEEKLY,
            WEEKLY_OBJECTIVE,
            MINIMUM_LEVEL,
            DISTINCT_REQUIRED,
        ),
    ).fetchall()
    period = completed_cycle(rows)
    if period is None:
        return []
    from wakfu_server.achievements import mission_toolkit

    return mission_toolkit.settle(
        db, store, character, f"moon-weekly-3772:{period}", "quest_completed", WEEKLY
    )
