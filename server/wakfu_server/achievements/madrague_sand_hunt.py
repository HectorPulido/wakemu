"""Original local Bilbiza outings for the native Gnat sand drops."""

from psycopg import DatabaseError
from psycopg_pool import PoolTimeout

from . import madrague_dialogue, recurring_turnin

SOURCE_TYPE = "LocalMadragueSandHunt"
MAP = 458
POSITION = (-62, -29, 0)
HUNTS = {
    "fine": (
        "bilbiza-fine-sand-hunt",
        2898,
        5901,
        2913,
        10,
        20413,
        (4018, 4019, 4020, 4021),
    ),
    "black": ("bilbiza-black-sand-hunt", 2903, 5906, 2901, 40, 20414, (4022,)),
}
BY_BINDING = {hunt[0]: hunt for hunt in HUNTS.values()}
DIRECTIONS = (
    "With Gnat's corresponding request active, go to Bilbiza's shore at "
    "(-62, -29) and use !localhunt madrague fine or !localhunt madrague black."
)


def criterion(hunt):
    _, quest, _, previous, _, _, _ = hunt
    return f"IsAchievementRunning({quest}) and IsAchievementComplete({previous}) and not IsHero()"


def validate_binding(row, definition):
    hunt = BY_BINDING.get(row["id"])
    if hunt is None:
        raise ValueError("Unknown Bilbiza sand hunt")
    _, quest, objective, _, level, _, references = hunt
    if (
        (row["quest_id"], row["objective_id"]) != (quest, objective)
        or row["source"]
        != dict(id=references[0], map_id=MAP, type=SOURCE_TYPE, auto=False)
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["approaches"] != [list(POSITION)]
        or row["roster"] != [{"reference": ref, "count": 1} for ref in references]
        or row["action"] != {"criterion": criterion(hunt), "effects": []}
        or definition["cjP"] != level
        or {goal["d"] for goal in definition["cjJ"]} != {objective}
    ):
        raise ValueError("Bilbiza sand hunt differs from its reviewed source")


def validate_source(row):
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_drops import native_drop_catalog
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns

    from .source_quest_encounters import ordinary_source_formation

    _, _, _, _, _, item, references = BY_BINDING[row["id"]]
    drops = native_drop_catalog()["monsters"]
    for reference in references:
        expected = dict(
            reference_id=item,
            probability=0.4 if reference in (4018, 4019, 4020) else 1.0,
            roll_count=-1,
            quantity_min=1,
            quantity_max=1,
            is_loot_table=False,
            complex_criteria=False,
            native_csE=-1,
            native_csF=0,
            conditions=[],
        )
        if [drop for drop in drops[reference] if drop["reference_id"] == item] != [
            expected
        ]:
            raise ValueError("The original Bilbiza sand drop changed")
    ordinary_source_formation(
        published_geometry(MAP),
        POSITION,
        references,
        native_actor_catalog(),
        set(),
        NativeSnColumns.from_published(MAP),
    )


def current_cycle(db, store, character, state, definition):
    """Require the actual current Gnat acceptance without turning in the sand."""
    quest = definition["d"]
    now_ms = int(store.now().timestamp() * 1000)
    if quest not in state["running"] or not madrague_dialogue.event_window_open(now_ms):
        return None
    cycle = recurring_turnin._cycle(
        definition, now_ms, madrague_dialogue.CYCLE["cycle_policy"]
    )
    accepted = recurring_turnin._last(db, character["id"], quest)
    if (
        accepted is not None
        and accepted["cycle_index"] == cycle
        and accepted["completed_at_ms"] is None
    ):
        return cycle
    return None


def active_groups(db, groups, *, now):
    """Keep expired unclaimed hunts out of world availability."""
    from . import source_quest_encounters as sources

    candidates = {
        tuple(group["key"]): f"quest-source-actor:{-group['members'][0]['id']}"
        for group in groups
        if tuple(group["key"][:2]) == (MAP, 0)
        and group["members"]
        and group["members"][0].get("ref") in (4018, 4022)
        and type(group["members"][0].get("id")) is int
        and group["members"][0]["id"] < 0
    }
    if not candidates:
        return groups
    receipts = {
        row["event_key"]: row
        for row in db.execute(
            "SELECT e.event_key,e.payload,c.cycle_index,c.completed_at_ms "
            "FROM character_achievement_events e LEFT JOIN LATERAL ("
            "SELECT cycle_index,completed_at_ms FROM character_recurring_mission_cycles "
            "WHERE character_id=e.character_id "
            "AND definition_id=(e.payload->>'madrague_quest')::int "
            "ORDER BY cycle_index DESC LIMIT 1) c ON TRUE "
            "WHERE e.event_key=ANY(%s) AND e.payload->>'binding'=ANY(%s)",
            (list(candidates.values()), list(BY_BINDING)),
        )
    }
    if not receipts:
        return groups
    visible = set()
    now_ms = int(now.timestamp() * 1000)
    if madrague_dialogue.event_window_open(now_ms):
        bindings = {
            row["id"]: row for row in sources._all_bindings() if row["id"] in BY_BINDING
        }
        for event_key, saved in receipts.items():
            receipt = saved["payload"]
            binding = bindings[receipt["binding"]]
            quest = binding["quest_id"]
            definition = next(
                row
                for row in sources._document_for(binding)["definitions"]
                if row["d"] == quest
            )
            cycle = recurring_turnin._cycle(
                definition, now_ms, madrague_dialogue.CYCLE["cycle_policy"]
            )
            if (
                receipt.get("madrague_quest") == quest
                and receipt.get("madrague_cycle") == cycle
                and saved["cycle_index"] == cycle
                and saved["completed_at_ms"] is None
            ):
                visible.add(event_key)
    return [
        group
        for group in groups
        if (event_key := candidates.get(tuple(group["key"]))) not in receipts
        or event_key in visible
    ]


def start(db, store, groups, character, variant):
    from . import source_quest_encounters as sources

    binding = HUNTS[variant][0]
    if (character["map_id"], character["instance_id"]) != (MAP, 0) or tuple(
        character[axis] for axis in "xyz"
    ) != POSITION:
        raise ValueError(DIRECTIONS)
    row = next((row for row in sources._all_bindings() if row["id"] == binding), None)
    if row is None or sources._publication(db, row) is None:
        raise ValueError("The Bilbiza sand hunt is temporarily unavailable.")
    eligible = sources._eligible(db, store, character, row)
    if eligible is None:
        raise ValueError(DIRECTIONS)
    cycle = current_cycle(db, store, character, *eligible)
    if cycle is None:
        raise ValueError(DIRECTIONS)
    prefix = f"{sources._spawn_key(row)}:{cycle}:"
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
        record = retained[0]
        receipt = record["payload"]
        if (
            len(retained) != 1
            or record["status"] != "available"
            or receipt.get("owner") != character["id"]
            or receipt.get("binding") != binding
            or receipt.get("group_key", [])[:2] != [MAP, 0]
            or receipt.get("source_sha256") != sources._source_digest(row)
            or receipt.get("members") != record["members"]
            or receipt.get("madrague_cycle") != cycle
        ):
            raise ValueError("Your previous Bilbiza sand hunt is unavailable.")
    else:
        run = db.execute(
            "SELECT count(*) AS n FROM character_achievement_events "
            "WHERE character_id=%s AND starts_with(event_key,%s)",
            (character["id"], prefix),
        ).fetchone()["n"]
        receipt = sources._spawn(
            db,
            store,
            groups,
            character,
            row,
            spawn_key=f"{prefix}{run}",
            madrague_cycle=cycle,
        )
    return dict(
        sources._encounter_result(character, row, receipt, receipt["members"]),
        manual_attack=True,
    )


def handle(app, command):
    from wakfu_server.application import source_quest_encounter_dispatch
    from wakfu_server.ecology_feedback import information
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.position_buffer import PositionOwnerBusy
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    args = command.lower().split()[2:]
    try:
        if (
            len(args) != 1
            or args[0] not in HUNTS
            or not state.loaded
            or app.environment_blocked()
            or state.environment_ticket is not None
        ):
            raise ValueError(DIRECTIONS)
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
                character = store.character(state.account_id, state.character["id"], db)
                _idle(db, character["id"], store.now())
                result = start(db, store, groups, character, args[0])
            source_quest_encounter_dispatch._apply(app, result)
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        runtime.send(
            state.connection,
            state.service,
            *information("The Bilbiza sand hunt is temporarily unavailable."),
        )
    except ValueError as error:
        runtime.send(state.connection, state.service, *information(str(error)))
