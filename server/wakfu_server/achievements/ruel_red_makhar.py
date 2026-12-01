"""Optional local Wild Estate hunt authored independently of scenario -1289."""

from copy import deepcopy
from contextlib import nullcontext
import struct

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from . import mission_progress, ruel_hunts, storage, wire

QUEST = 3984
OBJECTIVE = 8469
TARGET = 2768
MAP = 711
POSITION = (5, -15, -80)
BINDING = "ruel-wild-estate-3984"
SOURCE_TYPE = "LocalRuelFieldHunt"
ASSIGNMENT = "ruel-assign:3984"
OFFER = "Ruel has an optional local hunt in Wild Estate. Use !redmakhar accept while speaking with him."
TRACK = (
    "Local Red Makhar hunt: follow the Wild Estate trail to (5, -15, -80) "
    "and use !redmakhar track to find the Greater Wild Gobball."
)


def validate_binding(row, definition):
    if (
        row["id"] != BINDING
        or (row["quest_id"], row["objective_id"]) != (QUEST, OBJECTIVE)
        or row["source"] != dict(id=QUEST, map_id=MAP, type=SOURCE_TYPE, auto=False)
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["approaches"] != [list(POSITION)]
        or row["roster"] != [{"reference": TARGET, "count": 1}]
        or row["action"]
        != {
            "criterion": "IsAchievementComplete(3974) and IsAchievementActive(3984) and not IsHero()",
            "effects": [],
        }
        or definition["aHe"] != "False"
        or definition["cjG"] != ruel_hunts.CATEGORY
        or definition["cjP"] != 65
        or [item["d"] for item in definition["cjJ"]] != [OBJECTIVE]
        or [(item["d"], item["aeV"], item["ckl"]) for item in definition["cjK"]]
        != [(7060, 6, [102041]), (7099, 5, [21001, 10])]
    ):
        raise ValueError("Red Makhar lost its reviewed local hunt and native payout")


def _published(db):
    from . import source_quest_encounters

    row = next(
        (
            row
            for row in source_quest_encounters._all_bindings()
            if row["id"] == BINDING
        ),
        None,
    )
    if row is None or source_quest_encounters._publication(db, row) is None:
        return None
    return row


def validate_terrain():
    from wakfu_server import monsters
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns
    from .source_quest_encounters import ordinary_source_formation

    native = monsters.reference(TARGET)
    if (native["family_id"], native["min_level"], native["max_level"]) != (582, 65, 65):
        raise ValueError("Local Red Makhar hunt lost its reviewed Wild Estate opponent")
    ordinary_source_formation(
        published_geometry(MAP),
        POSITION,
        [TARGET],
        native_actor_catalog(),
        set(),
        NativeSnColumns.from_published(MAP),
    )


def _eligible_offer(state, character, now_ms):
    return (
        character["level"] >= 65
        and QUEST not in state["completed"]
        and ruel_hunts.available(
            state, ruel_hunts.load_catalog(), level=character["level"], now_ms=now_ms
        )[0]
        is not None
    )


def offer(db, state, character, now_ms):
    from . import source_quest_encounters

    return (
        _eligible_offer(state, character, now_ms)
        and _published(db) is not None
        and not source_quest_encounters._hero(db, character)
    )


def _assignment(character, source_sha256):
    return dict(
        kind=BINDING,
        owner=character["id"],
        account=character["account_id"],
        quest_id=QUEST,
        objective_id=OBJECTIVE,
        source_sha256=source_sha256,
    )


def assigned(db, character, source_sha256):
    saved = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], ASSIGNMENT),
    ).fetchone()
    return saved is not None and saved["payload"] == _assignment(
        character, source_sha256
    )


def _accept(db, store, character, session, row):
    from wakfu_server import npc_world, ruel_hunt_npc
    from wakfu_server.ecology_feedback import information

    from . import source_quest_encounters

    if (
        session is None
        or getattr(session, "ruel_red_makhar", None)
        != (character["id"], character["account_id"])
        or session.node_id is None
        or session.speaker_id != ruel_hunt_npc.ACTOR
        or not session.authorize_speaker(session.speaker_id, session.node_id)
        or not ruel_hunt_npc._enabled(db)
        or not npc_world.nearby(character, ruel_hunt_npc.placement())
        or source_quest_encounters._hero(db, character)
    ):
        raise ValueError("Speak to Ruel about the optional local hunt first.")
    before = storage.load_locked(db, character["id"])
    from wakfu_server import hunter_rotation

    now_ms = int(store.now().timestamp() * 1000)
    rotation_ms = hunter_rotation.effective_ms(db, now_ms)
    if not _eligible_offer(before, character, rotation_ms):
        raise ValueError(
            "Ruel's optional local hunt is unavailable for this character."
        )
    after = deepcopy(before)
    after["running"] = sorted(set(after["running"]) | {QUEST})
    mission_progress.auto_track(after, QUEST)
    if not storage.record_event(
        db,
        character["id"],
        ASSIGNMENT,
        _assignment(character, source_quest_encounters._source_digest(row)),
    ):
        raise ValueError("Ruel's optional local hunt was already assigned.")
    storage.store(db, character["id"], after)
    return [
        *wire.changes(character["id"], before, after, [], [], now_ms),
        information(TRACK),
    ]


def _track(db, store, groups, character, row):
    from . import source_quest_encounters

    if (character["map_id"], character["instance_id"]) != (MAP, 0) or tuple(
        character[axis] for axis in ("x", "y", "z")
    ) != POSITION:
        raise ValueError(TRACK)
    if source_quest_encounters._eligible(db, store, character, row) is None:
        raise ValueError("Ruel must assign this optional hunt to this character first.")
    result = source_quest_encounters._finish_action(db, store, groups, character, row)
    return dict(result, manual_attack=True)


def handle(app, text):
    from wakfu_server import npc_dialogue
    from wakfu_server.ecology_feedback import information
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.position_buffer import PositionOwnerBusy
    from wakfu_server.simple_item_actions import _idle
    from wakfu_server.application import source_quest_encounter_dispatch

    state, runtime = app.state, app.runtime
    try:
        command = text.lower().split()
        if command not in (["!redmakhar", "accept"], ["!redmakhar", "track"]):
            raise ValueError(
                "Use !redmakhar accept near Ruel or !redmakhar track in Wild Estate."
            )
        if (
            not state.loaded
            or app.environment_blocked()
            or state.environment_ticket is not None
        ):
            raise ValueError(
                "Finish your current action before continuing the local hunt."
            )
        tracking = command[1] == "track"
        groups = runtime.COMBAT_GROUPS
        session = state.npc_dialogue_session
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            location = {**state.character, **state.position}
            with groups.lock if tracking else nullcontext(), runtime.STORE.connection() as db:
                _leased_owner(
                    runtime.STORE, db, state.account_id, state.generation, location
                )
                character = runtime.STORE.character(
                    state.account_id, location["id"], db
                )
                if character is None or any(
                    character[key] != location[key]
                    for key in ("map_id", "instance_id", "x", "y", "z")
                ):
                    raise ValueError(
                        "Your position changed before the local hunt action."
                    )
                row = _published(db)
                if row is None:
                    raise ValueError(
                        "The optional local Red Makhar hunt is unavailable."
                    )
                _idle(db, character["id"], runtime.STORE.now())
                if tracking:
                    result = _track(db, runtime.STORE, groups, character, row)
                else:
                    packets = _accept(db, runtime.STORE, character, session, row)
            if tracking:
                source_quest_encounter_dispatch._apply(app, result)
            else:
                session.close()
                app.publish_settled_quest_packets(
                    [*packets, (npc_dialogue.NODE_RESPONSE, struct.pack(">i", 0))]
                )
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        runtime.send(
            state.connection,
            state.service,
            *information("The local hunt is temporarily unavailable.")
        )
    except ValueError as error:
        runtime.send(state.connection, state.service, *information(str(error)))
