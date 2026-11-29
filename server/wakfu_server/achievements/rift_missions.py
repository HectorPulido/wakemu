"""Authenticated Rift portal and terminal survival mission facts."""

from . import mission_toolkit


def entered(db, store, owner, run, source):
    """The portal initiator interacted; passengers did not use the object."""
    return mission_toolkit.settle(
        db,
        store,
        owner,
        token=f"rift-entry:{run['instance_id']}:{source['object_id']}",
        kind="rift_entered",
        reference=run["wave_definition_id"],
    )


def won(db, store, character, fight):
    """Called only after fresh authenticated winning-participant settlement."""
    state = fight.rift_wave_state
    if state.get("outcome") != "survived":
        return []
    receipt = db.execute(
        "SELECT r.wave_definition_id FROM rift_instances r "
        "JOIN rift_settlement_receipts s USING (instance_id,fight_id) "
        "WHERE r.instance_id=%s AND r.fight_id=%s AND r.status='won' AND s.outcome='won' "
        "AND r.members @> jsonb_build_array(%s::bigint) "
        "AND (r.catalog->>'map_id')::integer=%s",
        (
            state["instance_id"],
            fight.id,
            character["id"],
            character["map_id"],
        ),
    ).fetchone()
    if receipt is None or character.get("instance_id") != state["instance_id"]:
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"fight:{fight.id}",
        kind="rift_won",
        reference=receipt["wave_definition_id"],
    )
