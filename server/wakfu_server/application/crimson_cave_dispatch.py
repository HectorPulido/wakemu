"""Only accepted movement and the exact loaded cave interaction reach the survey."""

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import crimson_cave
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy


def _blocked(app):
    return (
        not app.state.loaded
        or app.environment_blocked()
        or app.environment_actor_is_hero()
        or app.state.environment_ticket is not None
    )


def _flush(app):
    app.runtime.flush_positions(
        account_id=app.state.account_id,
        generation=app.state.generation,
        character_id=app.state.character["id"],
    )


def _inform(app, message):
    app.runtime.send(app.state.connection, app.state.service, *information(message))


def movement(app, scene_path):
    state, runtime = app.state, app.runtime
    if state.character["instance_id"]:
        return
    path = [tuple(cell[axis] for axis in "xyz") for cell in scene_path]
    if crimson_cave.marked_crossing(path) is None:
        return
    try:
        if _blocked(app):
            return
        with runtime.POSITIONS.account_barrier(state.account_id):
            _flush(app)
            recorded = crimson_cave.record_crossing(
                runtime.STORE,
                state.account_id,
                state.generation,
                state.character["id"],
                path,
            )
    except (DatabaseError, PoolTimeout, PositionOwnerBusy, ValueError):
        _inform(app, "The cave trail could not be recorded. Cross the marker again.")
        return
    if recorded:
        _inform(app, crimson_cave.MECHANISM_HINT)


def interaction(app):
    state, runtime = app.state, app.runtime
    if not crimson_cave.requested(state.character, state.body):
        return False
    try:
        if _blocked(app):
            raise ValueError("The cave mechanism is unavailable during another action.")
        with runtime.POSITIONS.account_barrier(state.account_id):
            _flush(app)
            result = crimson_cave.activate(
                runtime.STORE,
                state.account_id,
                state.generation,
                {**state.character, **state.position},
            )
        if result is None:
            return False
        packets, message = result
        app.publish_settled_quest_packets(packets)
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        message = "The cave mechanism is temporarily unavailable."
    except ValueError as error:
        message = str(error)
    _inform(app, message)
    return True
