"""World-session publication for the owner of the Osamosa audience."""

from time import monotonic

from wakfu_server import osamosa_first_audience as audience
from wakfu_server.position_buffer import PositionOwnerBusy


def _ready(app):
    state = app.state
    return (
        state.loaded
        and audience.scope(state.character)
        and not app.environment_blocked()
    )


def _pending(app):
    state = app.state
    pending = getattr(state.connection, "pending_osamosa_audience", None)
    return (
        pending
        if audience.accepts(
            pending, state.character, state.account_id, state.generation
        )
        else None
    )


def _apply(app, operation, *args):
    state, runtime = app.state, app.runtime
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        return operation(
            runtime.STORE, state.account_id, state.generation, state.character, *args
        )


def poll(app):
    if not _ready(app) or _pending(app):
        return
    state = app.state
    now = monotonic()
    if now < getattr(state.connection, "osamosa_audience_poll_at", 0):
        return
    state.connection.osamosa_audience_poll_at = now + 3
    try:
        pending, packets = _apply(app, audience.offer)
    except (ValueError, PositionOwnerBusy) as error:
        app.runtime.record(event="osamosa_audience_offer_rejected", reason=str(error))
        return
    state.connection.pending_osamosa_audience = pending
    if packets:
        app.publish_settled_quest_packets(packets)


def callback(app, event):
    if event != audience.OPENING or not _ready(app):
        return False
    pending = _pending(app)
    if pending is None:
        return True
    packets = _apply(app, audience.complete, pending, event)
    if packets:
        app.state.connection.pending_osamosa_audience = None
        app.publish_settled_quest_packets(packets)
    return True
