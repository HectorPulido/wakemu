"""Settle the original Shadofang achievements on an authenticated D135 final."""

from functools import lru_cache
import json
from pathlib import Path

from . import engine, mission_dependencies, storage
from .earned_achievement_links import plan
from .native_dungeon_achievements import _singleton_outcome

PROFILE = (
    Path(__file__).with_name("dungeon_achievement_profiles") / "shadofang4259-4262.json"
)
DUNGEON = 135
BOSS = 4770
PROOF = dict(
    dungeon_definition_id=DUNGEON,
    template_id=138,
    map_id=1229,
    minimum_rooms=1,
    boss_references=(BOSS,),
)
FIRST_WIN, SIX_WINS, STRATEGY, JAILER = 4259, 4260, 4261, 4262
FUSION, ULTIMATE = 5712, 5722
VARIABLE = 696

COUNTERS = (
    (FIRST_WIN, 8796, 1),
    (SIX_WINS, 8797, 6),
)
SOURCES = (FIRST_WIN, SIX_WINS, STRATEGY)
AGGREGATE_OBJECTIVES = (8798, 8799, 8800)


@lru_cache(maxsize=1)
def source():
    document = json.loads(PROFILE.read_text())
    definitions = {int(key): value for key, value in document["definitions"].items()}
    if set(definitions) != {*SOURCES, JAILER} or any(
        row.get("native_class") != "aJM" or row.get("aqb") is not True
        for row in definitions.values()
    ):
        raise ValueError("Invalid native Shadofang achievement source")
    return document["native_metadata_revision"], definitions


def _combat_facts(fight, boss_id):
    """Snapshot boss markers at the normal or authenticated operator outcome."""
    from wakfu_server.combat_test_commands import winning_team_administrative_victory

    party = {
        actor.id: actor
        for actor in fight.actors.values()
        if actor.team == fight.winner and actor.controlled
    }
    no_ko = (
        bool(party)
        and all(actor.hp > 0 for actor in party.values())
        and not any(
            event["kind"] == "death" and event.get("actor_id") in party
            for event in fight.events
        )
    )
    states = {}
    terminal = None
    for event in fight.events:
        kind = event["kind"]
        if kind == "administrative_outcome":
            boss = fight.actors.get(boss_id)
            if (
                terminal is not None
                or boss is None
                or boss.controlled
                or boss.team == fight.winner
                or boss.hp != 0
                or not winning_team_administrative_victory(fight)
            ):
                continue
        elif event.get("actor_id") != boss_id:
            continue
        if kind in ("death", "administrative_outcome"):
            grades = {
                reference: max(
                    (level for state, level in states.values() if state == reference),
                    default=0,
                )
                for reference in (FUSION, ULTIMATE)
            }
            terminal = dict(
                no_ko=no_ko, fusion=grades[FUSION], ultimate=grades[ULTIMATE]
            )
        if kind == "state_removed":
            states.pop(event["uid"], None)
        if (
            kind == "state_applied"
            and event.get("state_id") in (FUSION, ULTIMATE)
            and event.get("instant") is False
        ):
            states[event["uid"]] = (event["state_id"], event["level"])
    return terminal


def _advance(before, event, definitions, facts, *, character, store, now_ms):
    rules = {
        "definitions": {
            achievement: dict(
                definition_id=achievement,
                prerequisites=[],
                objectives=[
                    dict(
                        objective_id=objective,
                        variable_id=VARIABLE,
                        operator=">=",
                        threshold=threshold,
                    )
                ],
                rewards=definitions[achievement]["cjK"],
            )
            for achievement, objective, threshold in COUNTERS
        },
        "breed_variables": {BOSS: VARIABLE},
    }
    after, intents, objectives, completed = engine.advance(
        before, event, rules, now_ms=now_ms
    )

    # One Ultimate criterion has two opposite display guards in the installed
    # definition. The first-win plan reveals 8877 after recording the win.
    # Retain an earned hidden marker when reading historical character state.
    ultimate = 8878 if 8878 in after["objectives"] else 8877
    strategy = {
        **definitions[STRATEGY],
        "cjJ": [
            row
            for row in definitions[STRATEGY]["cjJ"]
            if row["d"] in (8866, 8865, ultimate)
        ],
    }
    strategy_objectives = []
    if facts["no_ko"]:
        strategy_objectives.append(8866)
    if facts["fusion"] >= 3:
        strategy_objectives.append(8865)
    if facts["ultimate"] >= 5:
        strategy_objectives.append(ultimate)
    for definition, candidates in (
        (strategy, strategy_objectives),
        (definitions[JAILER], AGGREGATE_OBJECTIVES),
    ):
        for index, objective in enumerate(candidates):
            if definition["d"] == JAILER and SOURCES[index] not in after["completed"]:
                continue
            after, claims, progress, settled = plan(
                after,
                definition,
                objective,
                character=character,
                store=store,
                now_ms=now_ms,
            )
            intents += claims
            objectives += progress
            completed += settled
    return after, intents, objectives, completed


def settle(db, store, character, event, fight):
    from wakfu_server import dungeon_criteria
    from wakfu_server.dungeon_achievement_authority import queries_from_state

    if event.get("completed_dungeon_id") != DUNGEON or not _singleton_outcome(
        db,
        character,
        event,
        fight,
        PROOF,
        entry=(1233, 30692, 3674),
        level=200,
    ):
        return []
    ((boss_id, breed),) = event["original_monsters"]
    if breed != BOSS:
        return []
    facts = _combat_facts(fight, boss_id)
    if facts is None:
        return []
    revision, definitions = source()
    before = storage.load_locked(db, character["id"])
    now_ms = int(store.clock() * 1000)
    criterion = definitions[FIRST_WIN]["aHe"]
    if not dungeon_criteria.evaluate(
        store, criterion, character=character, queries=queries_from_state(before)
    ):
        return []
    rows = db.execute(
        "SELECT definition_id,data FROM native_quest_metadata_definitions "
        "WHERE revision=%s AND definition_id=ANY(%s)",
        (revision, sorted(definitions)),
    ).fetchall()
    if {row["definition_id"]: row["data"]["native"] for row in rows} != definitions:
        raise ValueError(
            "Shadofang achievements differ from imported native definitions"
        )
    if not storage.record_event(
        db,
        character["id"],
        f"native-shadofang-victory:{event['fight_id']}",
        dict(dungeon_id=DUNGEON, fight_id=event["fight_id"], **facts),
    ):
        return []
    planned = _advance(
        before,
        event,
        definitions,
        facts,
        character=character,
        store=store,
        now_ms=now_ms,
    )
    return mission_dependencies.settle(
        db, store, character, before, planned, definitions, (), now_ms=now_ms
    )["packets"]
