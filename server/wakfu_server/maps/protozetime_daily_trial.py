"""Explicit local repeatable factory encounter for the selected daily 5399."""

from copy import deepcopy
from pathlib import Path
import json

from psycopg.types.json import Jsonb

from wakfu_server import desolation_factory_trial as factory
from wakfu_server import hunter_rotation
from wakfu_server.dungeon_runtime_config import canonical_hash, prepare_configuration

QUEST = 5399
OBJECTIVE = 11109
BOSS = 5650
VERSION = 1
DEFINITION = 2001418
REGISTRATION = "local_protozetime_daily_offer"
ROUTE = "quest-offer-protozetime-daily-5399"
CRITERION = "IsAchievementRunning(5399)"
MARKER = "protozetime_daily_trial"
CATEGORY = 904
LEVEL = 231
ANCHOR_MS = 1346457600000
PERIOD_MS = 86400000
PROVENANCE = "Local daily factory challenge using the reviewed existing map 1418 encounter and actor 5650."
EXIT_POSITION = (-44, -6, 0)
EXIT_DESTINATION = {"map_id": 1401, "x": -37, "y": -281, "z": 16}
OFFER_POSITION = (-37, -280, 16)
FACTORY_PLAN = "3e1abd9bca769465b0374c286357aa5ebe8f2db5c6ca905115f891070d109d77"
FACTORY_TOPOLOGY = "17689c3601481509caab029c95d4436431fdf173669cab041f5e570899b7a2ea"
FACTORY_EXPLORATION = "ad0ec6c893b7cb7b9d0551f8e668f980c5dd007c7e13ae990b19e56f7865ddc6"
ACCEPTANCE = {
    "kind": "native_recurring_acceptance",
    "definition_id": QUEST,
    "source_kind": "npc_dialogue",
    "source_reference": 3819,
    "action_id": 703,
    "node_id": 6266,
    "choice_id": 14040,
    "category_id": CATEGORY,
}


def native_source_exclusions(topology):
    """Scope the shared public doorway out of the immutable private trial."""
    if (
        topology.get(MARKER) != {"maximum_members": 1}
        or topology["asset_map_id"] != factory.INTERIOR
    ):
        raise ValueError("Invalid Protozetime daily topology for native exits")
    return [
        dict(
            source_id=34986,
            source_sha256="aea4aabe1fd88937f6be3378b8385ef40e8e632e7f6af6366124fa5e40af2669",
            reason="The public factory doorway is outside this private trial's room.",
        )
    ]


def native_exploration_cells(topology):
    """Include the reviewed approach corridor in the sole trial room's walk area."""
    geometry = topology["exploration_geometry"]
    if (
        topology.get(MARKER) != {"maximum_members": 1}
        or topology["asset_map_id"] != factory.INTERIOR
        or [room["order"] for room in topology["rooms"]] != [1]
        or canonical_hash(geometry) != FACTORY_EXPLORATION
    ):
        raise ValueError("Invalid Protozetime daily exploration floor")
    return map(tuple, geometry["cells"])


def route_document():
    return dict(
        key=ROUTE,
        template_id=DEFINITION,
        definition_id=DEFINITION,
        entry_map_id=factory.SOURCE[0],
        entry_object_id=factory.SOURCE[1],
        destination_id=factory.SOURCE[2],
        start_map_id=factory.INTERIOR,
        criterion=CRITERION,
        registration_policy=REGISTRATION,
        native_definition_id=None,
        native_template_id=factory.TEMPLATE,
        native_localization_key="content.77.1418",
    )


def validate_route(raw, destination):
    factory.validate_destination(destination)
    if raw != route_document():
        raise ValueError("Invalid Protozetime daily route identity")


def resolve_offer(route, source):
    return factory.resolve_offer(route, source, key=ROUTE, criterion=CRITERION)


def configuration_candidate():
    """Build an independent pin from reviewed factory stock, without story hooks."""
    path = (
        Path(__file__).with_name("owned_story_profiles")
        / "desolation-factory-5348.v2.configuration.json"
    )
    stock = json.loads(path.read_bytes())
    plan, topology = stock["compiled_plan"], stock["topology"]
    if (
        canonical_hash(plan) != FACTORY_PLAN
        or canonical_hash(topology) != FACTORY_TOPOLOGY
    ):
        raise ValueError("Reviewed factory stock changed")
    plan = dict(
        plan,
        slug=ROUTE,
        source_url="",
        source_sha256=FACTORY_PLAN,
        definition_id=DEFINITION,
        template_id=DEFINITION,
        policy_mode=REGISTRATION,
    )
    plan["document_sha256"] = canonical_hash(
        {"stock_plan": FACTORY_PLAN, "route": route_document()}
    )
    topology = deepcopy(topology)
    del topology["owned_story_controller"], topology["native_story_exits"]
    topology.update(
        policy="native_mixed_victory_policy",
        progression_authority=PROVENANCE,
        physical_exit_objects=[
            dict(
                source_id=35007,
                destination_id=4696,
                room_order=1,
                position=list(EXIT_POSITION),
                native_approach_cells=[list(EXIT_POSITION)],
                destination=dict(EXIT_DESTINATION),
            )
        ],
    )
    topology[MARKER] = {"maximum_members": 1}
    (room,) = topology["rooms"]
    room["encounter_region"]["provenance"] = PROVENANCE
    room["encounter_scene"]["policy_id"] = ROUTE
    return prepare_configuration(
        plan, topology, route_document(), version=VERSION, provenance=PROVENANCE
    )


def policy(configuration):
    topology = configuration["topology"]
    selected = topology.get(MARKER)
    if selected is None:
        return None
    plan = configuration["compiled_plan"]
    rooms = plan["rooms"]
    if (
        selected != {"maximum_members": 1}
        or configuration["route"] != route_document()
        or configuration["version"] != VERSION
        or plan["definition_id"] != DEFINITION
        or len(rooms) != 1
        or rooms[0]["order"] != 1
        or [(m["ref_id"], m["role"], m["count"]) for m in rooms[0]["monsters"]]
        != [(BOSS, "boss", 1)]
        or any(
            name in topology
            for name in (
                "owned_story_controller",
                "owned_quest_encounter",
                "owned_object_trials",
                "native_story_exits",
                "entry_path_policy",
                "branch_routes",
            )
        )
    ):
        raise ValueError("Invalid owned Protozetime daily formation or policy")
    return selected


def admitted(db, account_id, character_id):
    """An ordinary current native NPC acceptance is required even at entry commit."""
    now_ms = db.execute(
        "SELECT floor(extract(epoch FROM CURRENT_TIMESTAMP)*1000)::bigint AS now_ms"
    ).fetchone()["now_ms"]
    rotation_ms = hunter_rotation.effective_ms(db, now_ms)
    return (
        db.execute(
            "SELECT 1 FROM recurring_hunter_acceptances a "
            "JOIN recurring_hunter_contracts c USING(definition_id,version) "
            "JOIN recurring_hunter_daily_choices q ON q.definition_id=a.definition_id "
            "AND q.version=a.version AND q.category_id=%s "
            "JOIN character_achievement_events e ON (e.character_id,e.event_key)=(a.character_id,a.acceptance_event_key) "
            "JOIN character_achievement_progress p ON p.character_id=a.character_id "
            "CROSS JOIN (SELECT %s::bigint AS now_ms) clock "
            "WHERE a.character_id=%s AND a.account_id=%s AND a.definition_id=%s AND a.version=%s "
            "AND a.completed_at_ms IS NULL AND a.expired_at_ms IS NULL "
            "AND c.objective_id=%s AND c.anchor_ms=%s AND c.period_ms=%s AND c.cooldown_ms=0 "
            "AND a.real_level>=c.minimum_level AND c.minimum_level=%s "
            "AND c.interpretation_policy='wakemu.daily-hunter-native-objective-final-room-v1' "
            "AND a.accepted_at_ms<=%s "
            "AND q.utc_day=clock.now_ms/86400000 "
            "AND a.period_index=(clock.now_ms-c.anchor_ms)/c.period_ms "
            "AND (GREATEST(a.accepted_at_ms,q.utc_day::bigint*86400000)-c.anchor_ms)/c.period_ms=a.period_index "
            "AND q.selected_at_ms<=GREATEST(a.accepted_at_ms,q.utc_day::bigint*86400000) "
            "AND e.payload @> %s AND e.payload->'selected_utc_day'=to_jsonb(q.utc_day) "
            "AND p.state->'running' @> %s",
            (
                CATEGORY,
                rotation_ms,
                character_id,
                account_id,
                QUEST,
                VERSION,
                OBJECTIVE,
                ANCHOR_MS,
                PERIOD_MS,
                LEVEL,
                now_ms,
                Jsonb(ACCEPTANCE),
                Jsonb([QUEST]),
            ),
        ).fetchone()
        is not None
    )


def require_entry(db, session, *, account_id, character_id):
    if (
        session["definition_id"] != DEFINITION
        or session["members"] != (character_id,)
        or not admitted(db, account_id, character_id)
    ):
        raise ValueError(
            "The daily factory trial requires its current solo hunter acceptance"
        )
