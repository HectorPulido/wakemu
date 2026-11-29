"""Scope Bank service interactions to the selected owner and position fence."""
import time

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server import enurado_bank_escape as bank
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy


def _feedback(app, message):
    state = app.state
    app.runtime.send(state.connection, state.service, *information(message))


def _flush(app):
    state = app.state
    app.runtime.flush_positions(
        account_id=state.account_id,
        generation=state.generation,
        character_id=state.character["id"],
    )


def handle(app):
    state, runtime = app.state, app.runtime
    identity = bank.selection(state.character, state.body)
    if identity is None:
        return False
    if getattr(state.connection, "enurado_bank_operation", None) is not None:
        return True
    try:
        if not state.loaded or app.environment_blocked():
            raise ValueError("The bank controls are unavailable during another action")
        with runtime.POSITIONS.account_barrier(state.account_id):
            _flush(app)
            if identity == bank.PREPARE:
                operation = bank.prepare(
                    runtime.STORE, state.account_id, state.generation, state.character
                )
                state.connection.enurado_bank_operation = operation
                if operation is not None:
                    _feedback(
                        app, "Stay by the service panel while you check the wiring."
                    )
                else:
                    _feedback(
                        app,
                        "The service relay is ready. Look for its switch on the lower floor.",
                    )
            else:
                route, saved, packets = bank.cross(
                    runtime.STORE, state.account_id, state.generation, state.character
                )
                app.publish_public_transport(
                    route,
                    saved,
                    generic_route=True,
                    before_bootstrap=lambda: app.publish_settled_quest_packets(packets),
                )
        return True
    except (DatabaseError, PoolTimeout, PositionOwnerBusy):
        _feedback(app, "The bank control is temporarily unavailable.")
    except ValueError as error:
        _feedback(app, str(error))
    return True


def poll(app):
    state, runtime = app.state, app.runtime
    operation = getattr(state.connection, "enurado_bank_operation", None)
    if operation is None:
        return
    current = state.character
    if (
        not state.loaded
        or current is None
        or (current["map_id"], current["instance_id"]) != (bank.MAP_ID, 0)
        or tuple(current[key] for key in "xyz") != operation.position
        or app.environment_blocked()
    ):
        state.connection.enurado_bank_operation = None
        return
    if time.monotonic() < operation.deadline:
        return
    state.connection.enurado_bank_operation = None
    try:
        with runtime.POSITIONS.account_barrier(state.account_id):
            _flush(app)
            if bank.complete(
                runtime.STORE, state.account_id, state.generation, current, operation
            ):
                _feedback(
                    app,
                    "The service relay is ready. Look for its switch on the lower floor.",
                )
    except (DatabaseError, PoolTimeout, PositionOwnerBusy, ValueError):
        _feedback(app, "Return to the service panel to finish the inspection.")
