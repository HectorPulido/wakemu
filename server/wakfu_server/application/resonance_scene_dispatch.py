"""Bind native Resonance scenes to the selected World session."""

from wakfu_server import resonance_scenes as scenes


def _ready(app):
    state = app.state
    return (
        state.loaded and state.character is not None and not app.environment_blocked()
    )


def _pending(app):
    state = app.state
    pending = getattr(state.connection, "pending_resonance_scene", None)
    if scenes.accepts(pending, state.account_id, state.generation, state.character):
        return pending
    state.connection.pending_resonance_scene = None
    return None


def dialogue(app):
    state, runtime = app.state, app.runtime
    if not _ready(app) or _pending(app):
        return
    if (
        state.character["map_id"] == scenes.AUDIENCE.map_id
        and state.body == scenes.BONTA_CHOICE
    ):
        start = scenes.start_audience
    elif (
        state.character["map_id"] == scenes.OFFICE.map_id
        and state.body in scenes.OFFICE_CHOICES
    ):
        start = scenes.start_office
    else:
        return
    pending, packets = start(
        runtime.STORE,
        state.account_id,
        state.generation,
        state.character,
        state.npc_dialogue_session,
        state.body,
        state.outcome["packets"],
    )
    state.connection.pending_resonance_scene = pending
    if packets:
        app.publish_settled_quest_packets(packets)


def movement(app, path):
    if not _ready(app) or _pending(app):
        return
    state, runtime = app.state, app.runtime
    end = scenes.night_ending(
        [tuple(cell[k] for k in ("x", "y", "z")) for cell in path]
    )
    if end is None:
        return
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        pending, packets = scenes.start_night(
            runtime.STORE, state.account_id, state.generation, state.character, end
        )
    state.connection.pending_resonance_scene = pending
    if packets:
        app.publish_settled_quest_packets(packets)


def callback(app, event):
    if event not in scenes.CALLBACKS:
        return False
    if not _ready(app):
        return True
    state, runtime = app.state, app.runtime
    pending = _pending(app)
    if pending is None or event != pending.event:
        return True
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        if pending.scene == scenes.DEFENSE:
            from wakfu_server.achievements import resonance_defense
            from . import source_quest_encounter_dispatch

            result = resonance_defense.admit(
                runtime.STORE,
                runtime.COMBAT_GROUPS,
                state.account_id,
                state.generation,
                state.character,
                pending,
                event,
            )
            state.connection.pending_resonance_scene = None
            if result is not None:
                app.publish_settled_quest_packets(
                    (scenes.packet(scenes.DEFENSE, scenes.DEFENSE.terminal),)
                )
                source_quest_encounter_dispatch._apply(app, result)
            return True
        pending, packets = scenes.complete(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            pending,
            event,
        )
    state.connection.pending_resonance_scene = pending
    if packets:
        app.publish_settled_quest_packets(packets)
    return True


def poll_defense(app):
    """Recover the actual battle aftermath or arm the owner at the real arena."""
    import time

    from wakfu_server.achievements import resonance_defense
    from wakfu_server.position_buffer import PositionOwnerBusy

    state, runtime = app.state, app.runtime
    # The session polls before consuming the queued 13130. During that
    # handoff there is no active fight yet, but its prelude already ended.
    if (
        getattr(state, "pending_guardian_attack", None) is not None
        or not _ready(app)
        or not resonance_defense.near_site(state.character)
    ):
        return
    previous = _pending(app)
    if previous is not None and previous.scene != scenes.DEFENSE:
        return
    now = time.monotonic()
    if now < getattr(state, "resonance_defense_poll_at", 0):
        return
    state.resonance_defense_poll_at = now + 3
    try:
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            pending, packets = resonance_defense.offer(
                runtime.STORE,
                state.account_id,
                state.generation,
                state.character,
                aftermath_only=previous is not None,
            )
    except (ValueError, PositionOwnerBusy) as error:
        runtime.record(event="resonance_defense_offer_rejected", reason=str(error))
        return
    # A verified win supersedes a stale prelude. Otherwise leave the current
    # callback armed without offering it again or extending its deadline.
    if pending is not None:
        state.connection.pending_resonance_scene = pending
    if packets:
        app.publish_settled_quest_packets(packets)


def poll_reunion(app):
    """Present or recover the pending reunion at its exact loaded cell."""
    from time import monotonic

    from wakfu_server.achievements import srambad_reunion
    from wakfu_server.position_buffer import PositionOwnerBusy

    state, runtime = app.state, app.runtime
    if not _ready(app) or not srambad_reunion.at_site(state.character) or _pending(app):
        return
    now = monotonic()
    if now < getattr(state, "srambad_reunion_poll_at", 0):
        return
    state.srambad_reunion_poll_at = now + 3
    try:
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            pending, packets = scenes.start_reunion(
                runtime.STORE, state.account_id, state.generation, state.character
            )
    except (ValueError, PositionOwnerBusy) as error:
        runtime.record(event="srambad_reunion_offer_rejected", reason=str(error))
        return
    state.connection.pending_resonance_scene = pending
    if packets:
        app.publish_settled_quest_packets(packets)
