"""The narrow owner-qualified public portals used by the Srambad opening."""

import struct
from uuid import uuid4

# Wire action and parameter both zero for these installed Generic choices.
# The first two columns identify the actual scene object, not a client endpoint.
PORTALS = {
    (839, 22367): ((-9, 3, 5),),
    (837, 22459): ((1, -1, 0), (3, -1, 0)),
    (837, 22461): ((-22, -13, 28),),
}
PREREQUISITE_AUDIENCE = "IsAchievementRunning(1954) or IsAchievementComplete(1954)"


def request(character, body):
    if character.get("instance_id") != 0 or len(body) != 12:
        return None
    identity, action, parameter = struct.unpack(">qHH", body)
    key = character["map_id"], identity
    if key not in PORTALS or action != 0 or parameter != 0:
        return None
    return key


def resolve(store, character, key, queries):
    """Apply the installed effect guards before choosing an exact public pose."""
    from wakfu_server import dungeon_criteria

    if tuple(character[name] for name in ("x", "y", "z")) not in PORTALS[key]:
        raise ValueError("Approach the portal before using it")

    def eligible(criterion):
        return dungeon_criteria.evaluate(
            store, criterion, character=character, queries=queries
        )

    if key == (839, 22367):
        if eligible("IsAchievementActive(4750)"):
            if eligible(
                "IsAchievementComplete(4750) or (IsAchievementRunning(4750) "
                "and IsAchievementObjectiveComplete(9861) "
                "and not IsAchievementObjectiveComplete(9865))"
            ):
                return (1289, 0, 0, 0, 7, 3248)
            # The second quest phase belongs to the owned guardian admission.
            return None
        if not eligible(PREREQUISITE_AUDIENCE):
            return None
        if eligible(
            "IsAchievementActive(1967) and not IsAchievementActive(1974) "
            "and not IsAchievementActive(4750)"
        ):
            return (837, 1, -1, 0, 5, 1026)
        return None
    if key == (837, 22459):
        if eligible("IsAchievementComplete(1967)"):
            return (839, -10, 2, 5, 1, 1064)
        return None
    if eligible("IsAchievementComplete(1973)"):
        return (843, 0, 0, 48, 1, 1070)
    return None


def transition(store, account_id, generation, snapshot, key, *, loaded, blocked):
    """Use the existing owner location transaction and settle 3988 at its source."""
    from wakfu_server import mission_transport
    from wakfu_server.achievements import mission_toolkit, storage
    from wakfu_server.dungeon_achievement_authority import queries_from_state
    from wakfu_server.simple_item_actions import _idle

    if not loaded or blocked:
        raise ValueError("Portal requires a loaded idle owner")
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, snapshot["id"], selected=True)
        actual = store.character(account_id, snapshot["id"], db)
        if (
            actual["instance_id"] != 0
            or actual["map_id"] != key[0]
            or any(actual[name] != snapshot[name] for name in ("map_id", "x", "y", "z"))
        ):
            raise ValueError("Portal requester has moved")
        _idle(db, actual["id"], store.now())
        mission = storage.load_locked(db, actual["id"])
        result = resolve(store, actual, key, queries_from_state(mission))
        if result is None:
            return None
        map_id, x, y, z, direction, effect = result
        dest = dict(map_id=map_id, instance_id=0, x=x, y=y, z=z, direction=direction)
        saved, packets = mission_transport.public_transition_locked(
            db, store, account_id, generation, actual, dest
        )
        if effect in (1026, 3248):
            # Temple objectives evaluate their native map-839 conditions at the source.
            # A failed settlement still rolls the exact map-837 move back.
            packets.extend(
                mission_toolkit.settle(
                    db,
                    store,
                    actual,
                    token=f"native-generic-portal:{uuid4().hex}",
                    kind="transport_entered",
                    reference=effect,
                )
            )
            saved = store.character(account_id, actual["id"], db)
        return saved, packets


def handle(session):
    state, runtime = session.state, session.runtime
    key = request(state.character, state.body)
    if key is None:
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        result = transition(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character,
            key,
            loaded=state.loaded,
            blocked=session.environment_blocked()
            or state.environment_ticket is not None,
        )
    if result is None:
        return False
    saved, packets = result
    session.publish_public_transport(
        {"direction": saved["direction"]}, saved, generic_route=True
    )
    session.publish_settled_quest_packets(packets)
    return True
