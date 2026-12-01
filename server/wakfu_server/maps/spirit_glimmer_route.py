"""A local owned entrance to the installed Spirit scene and exterior return."""

import json
from pathlib import Path

from wakfu_server.achievements.spirit_glimmer_investigation import (
    APPROACH,
    DEFINITION_SHA256,
    MAP,
)
from wakfu_server.achievements.spirit_glimmer_mission import (
    DEFEATED_SPIRIT,
    INVESTIGATED_CRASH,
    QUEST,
    SPIRIT_MAP,
)

ROUTE = "quest-offer-last-glimmer-5697"
REGISTRATION = "local_last_glimmer_site_offer"
DEFINITION = 1_001_476
VERSION = 2
ARRIVAL = (-23, -11, 0)
ARENA = (0, 0, 0)
BOSS = 5848
EXIT = (35935, 4787, (-24, -11, 0))
EXIT_SHA256 = "a7d23762c3801698f90a55d7a46fb2afe89071cf1e4d0c75ec86862bbd096ac3"
WALK_SHA256 = "58b255598e58d7072095ef278013a3fd2248ec689b9a8d470b02cdde921224a2"
CRITERION = (
    f"GetRealLevel() >= 96 and IsAchievementRunning({QUEST}) "
    f"and IsAchievementObjectiveComplete({INVESTIGATED_CRASH}) "
    f"and not IsAchievementObjectiveComplete({DEFEATED_SPIRIT})"
)
PROVENANCE = (
    "Local selected-owner expedition from the installed Frigost crash marker "
    "to the installed Spirit floor, singleton and return."
)


def route_document():
    # Internal offer/quest identifiers never enter the native teleporter menu.
    return {
        "key": ROUTE,
        "definition_id": DEFINITION,
        "template_id": DEFINITION,
        "entry_map_id": MAP,
        "entry_object_id": QUEST,
        "destination_id": INVESTIGATED_CRASH,
        "start_map_id": SPIRIT_MAP,
        "criterion": CRITERION,
        "registration_policy": REGISTRATION,
        "native_definition_id": None,
        "native_template_id": None,
        "native_localization_key": f"content.77.{SPIRIT_MAP}",
    }


def policy(configuration):
    from wakfu_server.dungeon_runtime_config import canonical_hash

    topology = configuration["topology"]
    if REGISTRATION not in topology:
        return None
    rooms = configuration["compiled_plan"]["rooms"]
    if (
        configuration["route"] != route_document()
        or configuration["version"] not in (1, VERSION)
        or topology[REGISTRATION] != {"maximum_members": 1}
        or topology["asset_map_id"] != SPIRIT_MAP
        or topology.get("physical_exit_objects") != [_exit_binding()]
        or (
            configuration["version"] == VERSION
            and canonical_hash(topology.get("exploration_geometry")) != WALK_SHA256
        )
        or len(rooms) != 1
        or rooms[0]["order"] != 1
        or [
            (monster["ref_id"], monster["count"], monster["role"])
            for monster in rooms[0]["monsters"]
        ]
        != [(BOSS, 1, "boss")]
    ):
        raise ValueError("Unqualified Last Glimmer owned scenario")
    return topology[REGISTRATION]


def _exit_binding():
    from wakfu_server import generic_transports
    from wakfu_server.dungeon_runtime_config import canonical_hash

    source_id, target_id, cell = EXIT
    source = generic_transports.source(SPIRIT_MAP, source_id)
    if source is None or canonical_hash(source) != EXIT_SHA256:
        raise ValueError("Last Glimmer lost the installed Spirit return portal")
    return {
        "source_id": source_id,
        "destination_id": target_id,
        "room_order": 1,
        "position": list(cell),
        "native_approach_cells": [list(cell)],
        "destination": {"map_id": MAP, **dict(zip("xyz", APPROACH))},
    }


def configuration_candidate():
    """Compile an uninstalled profile from the existing floor and solo boss."""
    from wakfu_server import monsters, native_catalog
    from wakfu_server.combat_geometry import (
        prepare_geometry,
        published_geometry,
        reachable,
    )
    from wakfu_server.dungeon_runtime_config import (
        canonical_hash,
        prepare_configuration,
    )

    path = Path(__file__).with_name("owned_story_profiles") / (
        "last-glimmer-5697.exploration.json"
    )
    exploration = json.loads(path.read_bytes())
    if canonical_hash(exploration) != WALK_SHA256:
        raise ValueError("Last Glimmer lost the reviewed native player walking graph")
    geometry = prepare_geometry(exploration)
    cells = reachable(ARRIVAL, geometry.cells, geometry.outgoing)
    if (
        geometry.map_id != SPIRIT_MAP
        or cells != geometry.cells
        or not cells <= published_geometry(SPIRIT_MAP).cells
        or not {ARENA, EXIT[2]} <= cells
    ):
        raise ValueError("Last Glimmer arena and return must share the installed floor")
    paths = native_catalog.document_hashes()
    route = route_document()
    source = canonical_hash(
        {
            "route": route,
            "native_quest": DEFINITION_SHA256,
            "return_source": EXIT_SHA256,
            "floor": paths[f"combat-maps/{SPIRIT_MAP}.json"],
            "walking": WALK_SHA256,
            "actor": paths["monsters.json"],
        }
    )
    actor = monsters.reference(BOSS)
    plan = {
        "slug": ROUTE,
        "source_url": "",
        "source_sha256": source,
        "document_sha256": source,
        "definition_id": DEFINITION,
        "template_id": DEFINITION,
        "asset_map_id": SPIRIT_MAP,
        "roster_ready": True,
        "diagnostics": [],
        "official": False,
        "policy_mode": REGISTRATION,
        "rooms": [
            {
                "order": 1,
                "diagnostics": [],
                "monsters": [
                    {
                        "name": actor["name"],
                        "ref_id": BOSS,
                        "role": "boss",
                        "count": 1,
                        "native_min_level": actor["min_level"],
                        "native_max_level": actor["max_level"],
                        "guide_min_level": None,
                        "guide_max_level": None,
                    }
                ],
            }
        ],
    }
    topology = {
        "asset_map_id": SPIRIT_MAP,
        "policy": "native_mixed_victory_policy",
        "progression_authority": PROVENANCE,
        "official_room_order_verified": False,
        "doors": [],
        "physical_doors": [],
        "physical_exit_objects": [_exit_binding()],
        "exploration_geometry": exploration,
        REGISTRATION: {"maximum_members": 1},
        "rooms": [
            {
                "order": 1,
                "anchor": list(ARENA),
                "requires": [],
                "cells": [list(cell) for cell in sorted(cells)],
            }
        ],
    }
    return prepare_configuration(
        plan, topology, route, version=VERSION, provenance=PROVENANCE
    )


def enter(store, positions, account, generation, identity, groups):
    from wakfu_server import dungeon_instances, dungeon_position_barrier
    from wakfu_server import dungeon_runtime, dungeon_transport
    from wakfu_server.achievements import storage
    from wakfu_server.achievements import spirit_glimmer_investigation as crash
    from wakfu_server.builds import effective_sheet_level
    from wakfu_server.combat_encounter_objective_spirit import _published_book
    from wakfu_server.combat_terrain import map_geometry
    from wakfu_server.dungeon_runtime_config import active_configuration
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    def transition(allowed_accounts):
        with store.connection() as db:
            if not crash._enabled(db):
                raise ValueError("The crash site expedition is unavailable.")
            character = store.character(account, identity, db)
            if character is None or not crash._at_crash(character):
                raise ValueError("Return to the crash site on the Frigost ice floe.")
            _leased_owner(store, db, account, generation, character)
            _idle(db, identity, store.now())
            if (
                character["level"] < 96
                or effective_sheet_level(character, character["active_build_index"])
                < 96
            ):
                raise ValueError("Use a level 96 or higher build to enter.")
            journal = storage.load_locked(db, identity)
            if (
                QUEST not in journal["running"]
                or INVESTIGATED_CRASH not in journal["objectives"]
                or DEFEATED_SPIRIT in journal["objectives"]
            ):
                raise ValueError("Examine the crash site before entering.")
            configuration = active_configuration(db, ROUTE)
            if (
                policy(configuration) is None
                or configuration["version"] != VERSION
                or not _published_book()
            ):
                raise ValueError("The crash site expedition is unavailable.")
            route = dungeon_instances.route(ROUTE)
            source = {"kind": REGISTRATION, "character_id": identity}
            resolved = {
                "route": route,
                "source": source,
                "native_destination": {"cyW": 0, "item_reference": 0},
                "difficulty_selection": None,
                "destination": {
                    "map_id": SPIRIT_MAP,
                    "direction": 5,
                    **dict(zip("xyz", ARRIVAL)),
                },
            }

            def initialize(entry_db, session):
                if session["definition_id"] != DEFINITION or session["members"] != (
                    identity,
                ):
                    raise ValueError("Enter the crash site expedition without a party.")
                dungeon_runtime.initialize_instance(
                    entry_db,
                    session,
                    groups=groups,
                    geometry=map_geometry(SPIRIT_MAP),
                    store=store,
                )

            return dungeon_transport.enter_resolved(
                store,
                account,
                generation,
                identity,
                resolved,
                criterion_allowed=lambda current, expression: expression == CRITERION
                and current["level"] >= 96,
                source_allowed=lambda current, candidate: candidate == source
                and current["id"] == identity
                and current["account_id"] == account
                and crash._at_crash(current),
                initialize_instance=initialize,
                resolve_destination=dungeon_runtime.entry_destination,
                allowed_position_accounts=allowed_accounts,
                _db=db,
            )

    return dungeon_position_barrier.run_party_entry(
        store, positions, account, identity, transition=transition
    )
