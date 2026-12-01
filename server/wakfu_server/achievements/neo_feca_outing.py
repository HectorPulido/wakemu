"""Scoped local excursion for the original Feca enchantment drop source."""

from . import neo_raid_contracts as neo, neo_raid_scope, storage

BINDING = "neo-d218-feca-outing"
SOURCE_TYPE = "LocalNeoFecaOuting"
MAP = 1252
POSITION = (-20, -148, -60)
MONSTER = 5841
ITEM = 29719
COUNT = 4
ROUTE = neo.BY_DUNGEON[218]
CRITERION = "IsAchievementComplete(5609) and not IsHero()"
DIRECTIONS = (
    "Use !neo feca at (-20, -148) near the Neopandora entrance to look for the "
    "Feca enchantment. Defeat the roaming spirits to earn their normal drops."
)


def validate_binding(row, definition):
    if (
        row["id"] != BINDING
        or (row["quest_id"], row["objective_id"]) != (neo.INTRODUCTION, 11565)
        or row["source"] != dict(id=MONSTER, map_id=MAP, type=SOURCE_TYPE, auto=False)
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["approaches"] != [list(POSITION)]
        or row["roster"] != [{"reference": MONSTER, "count": COUNT}]
        or row["action"] != {"criterion": CRITERION, "effects": []}
        or {goal["d"] for goal in definition["cjJ"]} != {11563, 11564, 11565}
    ):
        raise ValueError("The Feca outing differs from its reviewed source")


def validate_source():
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_drops import native_drop_catalog
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns
    from .source_quest_encounters import ordinary_source_formation

    rows = [
        value
        for value in native_drop_catalog()["monsters"][MONSTER]
        if value["reference_id"] == ITEM
    ]
    if rows != [
        dict(
            reference_id=ITEM,
            probability=0.005,
            roll_count=-1,
            quantity_min=1,
            quantity_max=1,
            is_loot_table=False,
            complex_criteria=False,
            native_csE=1,
            native_csF=0,
            conditions=[],
        )
    ]:
        raise ValueError("The original Feca enchantment drop changed")
    ordinary_source_formation(
        published_geometry(MAP),
        POSITION,
        [MONSTER] * COUNT,
        native_actor_catalog(),
        set(),
        NativeSnColumns.from_published(MAP),
    )


def eligible(db, store, character, state):
    from wakfu_server.dungeon_achievement_authority import queries_from_state
    from .source_quest_encounters import _hero

    if (
        (character["map_id"], character["instance_id"]) != (MAP, 0)
        or neo.INTRODUCTION not in state["completed"]
        or _hero(db, character)
    ):
        return False
    scope = neo_raid_scope.for_owner(db, character)
    if scope is None:
        return False
    key = "native_neo_raid_218"
    route = db.execute(
        "SELECT policy_version FROM dungeon_runtime_active_configurations WHERE route_key=%s",
        (key,),
    ).fetchone()
    return (
        route is not None
        and scope.route_pins().get(218) == (key, route["policy_version"])
        and neo.entrance_allowed(
            store,
            character,
            ROUTE,
            scoped_neo=True,
            unlocked=scope.unlocked,
            queries=queries_from_state(state),
        )
    )


def start(db, store, groups, character):
    from . import source_quest_encounters as sources

    state = storage.load_locked(db, character["id"])
    if tuple(character[axis] for axis in "xyz") != POSITION or not eligible(
        db, store, character, state
    ):
        raise ValueError(DIRECTIONS)
    row = next((row for row in sources._all_bindings() if row["id"] == BINDING), None)
    if row is None or sources._publication(db, row) is None:
        raise ValueError("The Feca outing is temporarily unavailable.")
    prefix = sources._spawn_key(row) + ":"
    retained = db.execute(
        "SELECT e.payload,g.members,g.status FROM character_achievement_events e "
        "JOIN combat_groups g ON (g.map_id,g.instance_id,g.group_id)="
        "((e.payload->'group_key'->>0)::int,(e.payload->'group_key'->>1)::bigint,"
        "(e.payload->'group_key'->>2)::bigint) "
        "WHERE e.character_id=%s AND starts_with(e.event_key,%s) "
        "AND g.status IN ('available','fighting')",
        (character["id"], prefix),
    ).fetchall()
    if retained:
        if len(retained) != 1:
            raise ValueError("Your previous Feca outing groups cannot be reused.")
        record = retained[0]
        receipt = record["payload"]
        if (
            record["status"] != "available"
            or receipt.get("owner") != character["id"]
            or receipt.get("binding") != BINDING
            or receipt.get("group_key", [])[:2] != [MAP, 0]
            or receipt.get("source_sha256") != sources._source_digest(row)
            or receipt.get("members") != record["members"]
        ):
            raise ValueError("Your previous Feca outing group cannot be reused.")
    else:
        next_run = db.execute(
            "SELECT count(*) AS n FROM character_achievement_events "
            "WHERE character_id=%s AND starts_with(event_key,%s)",
            (character["id"], prefix),
        ).fetchone()["n"]
        receipt = sources._spawn(
            db, store, groups, character, row, spawn_key=f"{prefix}{next_run}"
        )
    return dict(
        sources._encounter_result(character, row, receipt, receipt["members"]),
        manual_attack=True,
    )


def handle(app):
    from wakfu_server.application import source_quest_encounter_dispatch
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    if (
        not state.loaded
        or app.environment_blocked()
        or state.environment_ticket is not None
    ):
        raise ValueError("Finish your current action before starting the Feca outing.")
    store, groups = runtime.STORE, runtime.COMBAT_GROUPS
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        with groups.lock, store.connection() as db:
            _leased_owner(
                store, db, state.account_id, state.generation, state.character
            )
            current = store.character(state.account_id, state.character["id"], db)
            _idle(db, current["id"], store.now())
            result = start(db, store, groups, current)
        source_quest_encounter_dispatch._apply(app, result)
    return True
