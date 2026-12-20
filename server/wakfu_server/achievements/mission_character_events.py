"""Trusted character lifecycle producer for finite reviewed intro activations.

No quest is inferred from visibility or level alone. Only published indexed
character_ready declarations participate, with native eligibility and explicit
reviewed minimum-level evidence. Callers own normal account/character custody.
"""

from contextvars import ContextVar
import logging

from . import mission_toolkit

_ACTIVE = ContextVar("reviewed_character_intro_producers", default=frozenset())


def _current(db, store, character):
    current = store.character(character["account_id"], character["id"], db)
    if current is None or (current["id"], current["account_id"]) != (
        character["id"],
        character["account_id"],
    ):
        raise ValueError("Character lifecycle producer lost its persisted owner")
    if type(current["level"]) is not int or current["level"] <= 0:
        raise ValueError("Character lifecycle producer needs its real persisted level")
    return current


def _emit(db, store, character, token):
    identity = character["id"]
    if identity in _ACTIVE.get():
        return []
    guard = _ACTIVE.set(_ACTIVE.get() | {identity})
    try:
        packets = []
        current = _current(db, store, character)
        while True:
            observed = current["level"]
            packets.extend(
                mission_toolkit.settle(
                    db,
                    store,
                    current,
                    f"{token}:level:{observed}",
                    "character_ready",
                    0,
                )
            )
            # Settlement may drain other already-earned rewards. Observe their
            # final level after their outbox rows are delivered, without nested
            # settlement of the currently executing entitlement.
            current = _current(db, store, current)
            if current["level"] <= observed:
                return packets
    finally:
        _ACTIVE.reset(guard)


def level_changed(db, store, character, previous_level):
    """Consume an actual mutation after durable XP/level reconciliation."""
    if type(previous_level) is not int or previous_level <= 0:
        raise ValueError("Missing prior real character level")
    current = _current(db, store, character)
    if current["level"] <= previous_level:
        return []
    from . import mentorship

    packets = mentorship.level_changed(db, store, current, previous_level)
    packets.extend(
        _emit(db, store, current, f"real-level:{previous_level}:{current['level']}")
    )
    return packets


def after_combat(db, store, character, fight_id):
    """Normal settlement supplies an actual durable fight-reward level origin."""
    row = db.execute(
        "SELECT start_level FROM fight_rewards WHERE fight_id=%s AND character_id=%s AND account_id=%s",
        (fight_id, character["id"], character["account_id"]),
    ).fetchone()
    return (
        [] if row is None else level_changed(db, store, character, row["start_level"])
    )


def ready(store, account_id, generation, character):
    """Post-bootstrap readiness authenticates the actual selected character."""
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.mission_transport import reconcile_sadida_arrival

    with store.connection() as db:
        _leased_owner(store, db, account_id, generation, character)
        current = _current(db, store, character)
        from . import mentorship

        packets = mentorship.ready(db, store, current)
        from . import native_dungeon_entry_objectives
        from . import spring_missions

        packets.extend(native_dungeon_entry_objectives.settle(db, store, current))
        packets.extend(spring_missions.ready(db, store, current))
        packets.extend(
            _emit(
                db,
                store,
                current,
                f"selected-ready:{generation}:{current['map_id']}:{current.get('instance_id', 0)}",
            )
        )
        if mentorship._has_level_52_history(db, current["account_id"]):
            packets.extend(mentorship.drain_pending(db, store, current))
        if current.get("map_id") == 1385:
            from . import rii_starter_seed

            packets.extend(rii_starter_seed.recover_if_stranded(db, store, current))
        packets.extend(reconcile_sadida_arrival(db, store, current))
        try:
            with db.transaction():
                recovered = mission_toolkit.reconcile_parent_links(db, store, current)
        except Exception:
            logging.getLogger(__name__).exception(
                "Parent mission reconciliation failed for character %s", current["id"]
            )
        else:
            packets.extend(recovered)
        from wakfu_server.objectives import moon_weekly_prerequisite

        try:
            with db.transaction():
                followup = moon_weekly_prerequisite.reconcile(db, store, current)
        except Exception:
            logging.getLogger(__name__).exception(
                "Moon weekly prerequisite settlement failed for character %s",
                current["id"],
            )
        else:
            packets.extend(followup)
        return packets
