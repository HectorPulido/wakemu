"""Local crash examination on the installed Last Glimmer objective marker."""

from copy import deepcopy
import logging

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from . import mission_dependencies, mission_progress, storage
from .conversation import _digest
from .spirit_glimmer_mission import INVESTIGATED_CRASH, QUEST

SETTING = "local_spirit_glimmer_investigation_v1"
MAP = 504
CRASH = (54, -28, 0)
APPROACH = (53, -28, 0)
DEFINITION_SHA256 = "cac31b8fbf62a37010ad11cb1d886af7f8fc66a444a82e196ee03396e04f8035"
EVENT = "last-glimmer:local-crash-examination"


def _enabled(db):
    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    return row is not None and row["value"] == {"enabled": True}


def _at_crash(character):
    return (character["map_id"], character["instance_id"]) == (MAP, 0) and tuple(
        character[axis] for axis in "xyz"
    ) in (CRASH, APPROACH)


def _definition(db):
    row = db.execute(
        "SELECT data->'native' AS definition FROM native_quest_metadata_definitions "
        "WHERE revision=(SELECT revision FROM native_quest_metadata_releases "
        "ORDER BY imported_at DESC LIMIT 1) AND definition_id=%s",
        (QUEST,),
    ).fetchone()
    if row is None or _digest(row["definition"]) != DEFINITION_SHA256:
        raise ValueError("The Last Glimmer investigation lacks its reviewed source.")
    return row["definition"]


def investigate(db, store, character):
    """Advance the quest from an actual, selected owner's local examination."""
    if not _enabled(db) or character["level"] < 96 or not _at_crash(character):
        raise ValueError(
            "Investigate the crash site on the Frigost ice floe at level 96."
        )
    before = storage.load_locked(db, character["id"])
    if QUEST in before["completed"] or INVESTIGATED_CRASH in before["objectives"]:
        return []
    definition = _definition(db)
    now_ms = int(store.now().timestamp() * 1000)
    assigned = deepcopy(before)
    if QUEST not in assigned["running"]:
        assigned["running"] = sorted([*assigned["running"], QUEST])
        mission_progress.auto_track(assigned, QUEST)
    planned = mission_progress.advance_objective(
        assigned,
        definition,
        INVESTIGATED_CRASH,
        character=character,
        store=store,
        now_ms=now_ms,
    )
    if not storage.record_event(
        db,
        character["id"],
        EVENT,
        {
            "quest_id": QUEST,
            "objective_id": INVESTIGATED_CRASH,
            "map_id": MAP,
            "position": [character[axis] for axis in "xyz"],
            "source": "local_examination_at_installed_objective_marker",
            "definition_sha256": DEFINITION_SHA256,
        },
    ):
        raise ValueError(
            "Last Glimmer crash examination conflicts with quest progress."
        )
    result = mission_dependencies.settle(
        db, store, character, before, planned, {QUEST: definition}, (), now_ms=now_ms
    )
    return result["packets"]


def handle(app, text):
    from wakfu_server.ecology_feedback import information
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.position_buffer import PositionOwnerBusy
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    try:
        command = text.lower().split()
        if command not in (["!glimmer", "investigate"], ["!glimmer", "enter"]):
            raise ValueError(
                "Use !glimmer investigate or !glimmer enter at the Frigost crash site."
            )
        if (
            not state.loaded
            or app.environment_blocked()
            or state.environment_ticket is not None
            or app.environment_actor_is_hero()
        ):
            raise ValueError("Examine the site as the selected character while idle.")
        if command[1] == "enter":
            from wakfu_server import spirit_glimmer_route

            spirit_glimmer_route.enter(
                runtime.STORE,
                runtime.POSITIONS,
                state.account_id,
                state.generation,
                state.character["id"],
                runtime.COMBAT_GROUPS,
            )
            app.deliver_dungeon_transitions(before_action=True)
            return
        with runtime.POSITIONS.account_barrier(state.account_id):
            identity = state.character["id"]
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=identity,
            )
            position = {**state.character, **state.position}
            with runtime.STORE.connection() as db:
                _leased_owner(
                    runtime.STORE, db, state.account_id, state.generation, position
                )
                current = runtime.STORE.character(state.account_id, identity, db)
                if current is None or any(
                    current[key] != position[key]
                    for key in ("map_id", "instance_id", "x", "y", "z")
                ):
                    raise ValueError("Your position changed before the examination.")
                _idle(db, identity, runtime.STORE.now())
                packets = investigate(db, runtime.STORE, current)
            app.publish_settled_quest_packets(
                [
                    *packets,
                    information(
                        "You have examined the crash site. Use !glimmer enter to investigate further."
                    ),
                ]
            )
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        logging.getLogger(__name__).exception("Last Glimmer examination deferred")
        runtime.send(
            state.connection,
            state.service,
            *information("The crash site examination is temporarily unavailable."),
        )
    except ValueError as error:
        runtime.send(state.connection, state.service, *information(str(error)))
