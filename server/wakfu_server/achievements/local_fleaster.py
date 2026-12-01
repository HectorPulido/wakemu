"""An optional owner-only fair challenge for the installed Fleaster counter."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from . import catalog

BINDING = "fair-fleaster-counter"
SOURCE_TYPE = "LocalFleasterCounter"
MAP = 337
POSITION = (45, -119, 0)
VARIABLE = 559
FORMATION = ((3644, 2), (3645, 3), (3646, 3))
CRITERION = "IsAchievementRunning(3299) and not IsHero()"
GOALS = ((2611, 5177, 30, 4156, 134), (3299, 6973, 200, 5585, 464))
DIRECTIONS = (
    "Use !localhunt fleaster at the fair (45, -119, 0) "
    "while the Fleaster hunt is active."
)


def validate_binding(row, definition):
    if (
        row["id"] != BINDING
        or (row["quest_id"], row["objective_id"]) != (3299, 6973)
        or row["source"] != dict(id=3299, map_id=MAP, type=SOURCE_TYPE, auto=False)
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["approaches"] != [list(POSITION)]
        or row["roster"]
        != [{"reference": reference, "count": count} for reference, count in FORMATION]
        or row["action"] != {"criterion": CRITERION, "effects": []}
        or [objective["d"] for objective in definition["cjJ"]] != [6973]
    ):
        raise ValueError(
            "The local Fleaster challenge differs from its reviewed source"
        )


def validate_terrain():
    from wakfu_server import monsters
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns

    from .source_quest_encounters import ordinary_source_formation

    references = []
    for breed, count in FORMATION:
        if monsters.reference(breed)["family_id"] != 745:
            raise ValueError("The local Fleaster challenge lost its native family")
        references.extend([breed] * count)
    ordinary_source_formation(
        published_geometry(MAP),
        POSITION,
        references,
        native_actor_catalog(),
        set(),
        NativeSnColumns.from_published(MAP),
    )


def validate_counter(db):
    rules = catalog.load(db)
    for breed, _ in FORMATION:
        if rules["breed_variables"].get(breed) != VARIABLE:
            raise ValueError("The native Fleaster counter is unavailable")
    for quest, objective, threshold, reward, title in GOALS:
        rule = rules["definitions"].get(quest, {})
        if rule.get("objectives") != [
            {
                "objective_id": objective,
                "variable_id": VARIABLE,
                "operator": ">=",
                "threshold": threshold,
            }
        ] or [
            (row["d"], row["aeV"], row["ckl"]) for row in rule.get("rewards", ())
        ] != [
            (reward, 2, [title])
        ]:
            raise ValueError("The native Fleaster milestones are unavailable")


def start(db, store, groups, character, row):
    from . import source_quest_encounters as sources

    if (character["map_id"], character["instance_id"]) != (MAP, 0) or tuple(
        character[axis] for axis in "xyz"
    ) != POSITION:
        raise ValueError(DIRECTIONS)
    if row is None or sources._publication(db, row) is None:
        raise ValueError("The local Fleaster challenge is unavailable")
    eligible = sources._eligible(db, store, character, row)
    if eligible is None:
        raise ValueError(DIRECTIONS)
    validate_counter(db)
    journal, _ = eligible
    creation_key = sources._spawn_key(row) + ":"
    retained = db.execute(
        "SELECT e.payload,g.members,g.status FROM character_achievement_events e "
        "JOIN combat_groups g ON (g.map_id,g.instance_id,g.group_id)="
        "((e.payload->'group_key'->>0)::int,(e.payload->'group_key'->>1)::bigint,"
        "(e.payload->'group_key'->>2)::bigint) "
        "WHERE e.character_id=%s AND starts_with(e.event_key,%s) "
        "AND g.status IN ('available','fighting')",
        (character["id"], creation_key),
    ).fetchall()
    if retained:
        (saved,) = retained
        receipt = saved["payload"]
        if (
            saved["status"] != "available"
            or receipt["owner"] != character["id"]
            or receipt["binding"] != BINDING
            or receipt["group_key"][:2] != [MAP, 0]
            or receipt["source_sha256"] != sources._source_digest(row)
            or receipt["members"] != saved["members"]
        ):
            raise ValueError("The existing Fleaster group cannot be started now")
    else:
        count = int(journal["variables"].get(str(VARIABLE), 0))
        receipt = sources._spawn(
            db,
            store,
            groups,
            character,
            row,
            spawn_key=f"{creation_key}{count}",
        )
    return dict(
        sources._encounter_result(character, row, receipt, receipt["members"]),
        manual_attack=True,
    )


def handle(app, text):
    from wakfu_server.application import source_quest_encounter_dispatch
    from wakfu_server.ecology_feedback import information
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.position_buffer import PositionOwnerBusy
    from wakfu_server.simple_item_actions import _idle

    from . import source_quest_encounters as sources

    state, runtime = app.state, app.runtime
    try:
        if text.lower().split() != ["!localhunt", "fleaster"]:
            raise ValueError(DIRECTIONS)
        if (
            not state.loaded
            or app.environment_blocked()
            or state.environment_ticket is not None
        ):
            raise ValueError(
                "Finish your current action before starting the local hunt"
            )
        groups = runtime.COMBAT_GROUPS
        store = runtime.STORE
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            location = {**state.character, **state.position}
            with groups.lock, store.connection() as db:
                _leased_owner(store, db, state.account_id, state.generation, location)
                character = store.character(state.account_id, location["id"], db)
                if character is None or any(
                    character[key] != location[key]
                    for key in ("map_id", "instance_id", "x", "y", "z")
                ):
                    raise ValueError("Your position changed before the local hunt")
                _idle(db, character["id"], store.now())
                row = next(
                    (item for item in sources._all_bindings() if item["id"] == BINDING),
                    None,
                )
                result = start(db, store, groups, character, row)
            source_quest_encounter_dispatch._apply(app, result)
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        runtime.send(
            state.connection,
            state.service,
            *information("The local hunt is temporarily unavailable."),
        )
    except ValueError as error:
        runtime.send(state.connection, state.service, *information(str(error)))
