"""Record the original village survey that precedes the archived royal route."""

from wakfu_server.achievements import storage
from wakfu_server.ecology_feedback import information
from wakfu_server.npc_approach_target import exploration_geometry
from wakfu_server.simple_item_actions import _idle


MAP = 1384
PROFILE = "wabbit-legacy-royal-passage"
QUEST = 1409
PREDECESSOR = 1408
OBJECTIVE = 2599
CHECKPOINTS = ((-62, -51, 6), (-61, -49, 6), (-64, -55, 6))
REGISTRY = (-62, -56, 6)
LANDINGS = (*CHECKPOINTS, REGISTRY)
RECEIPTS = tuple(
    f"wabbit-royal-survey:v1:{step}" for step in range(1, len(CHECKPOINTS) + 1)
)
GUIDANCE = (
    "Village survey started. Walk to the second stop at (-61, -49).",
    "Second stop recorded. Follow the lane to the last stop at (-64, -55).",
    "Village survey complete. Walk to the registry stop at (-62, -56) to file it.",
)
_ATTESTATION = object()


def _payload(cell):
    return {"map_id": MAP, "cell": list(cell)}


def _receipts(db, character_id):
    return {
        row["event_key"]: row["payload"]
        for row in db.execute(
            "SELECT event_key,payload FROM character_achievement_events "
            "WHERE character_id=%s AND event_key=ANY(%s)",
            (character_id, list(RECEIPTS)),
        ).fetchall()
    }


def attest(db, character, event):
    """Qualify the current owner's exact survey only during its two settlements."""
    destination = {PREDECESSOR: CHECKPOINTS[-1], OBJECTIVE: REGISTRY}.get(
        event.get("reference")
    )
    if (
        event["kind"] != "world_walk_checkpoint"
        or event["quantity"] != 1
        or destination is None
        or (character["map_id"], character["instance_id"]) != (MAP, 0)
        or tuple(character[axis] for axis in "xyz") != destination
        or _receipts(db, character["id"])
        != dict(zip(RECEIPTS, map(_payload, CHECKPOINTS)))
    ):
        raise ValueError("Legacy royal admission requires the original village survey")
    return dict(character, _wabbit_royal_survey=(_ATTESTATION, character["id"]))


def attested(character):
    return character.get("_wabbit_royal_survey") == (_ATTESTATION, character.get("id"))


def _settle(db, store, actual, reference):
    from wakfu_server.achievements import mission_toolkit

    return mission_toolkit.settle(
        db,
        store,
        actual,
        token=f"wabbit-royal-survey:v1:handoff:{reference}",
        kind="world_walk_checkpoint",
        reference=reference,
        only_profile=PROFILE,
    )


def _walk_edge(geometry, origin, target):
    outgoing = geometry.outgoing.get(origin, ())
    if target in outgoing:
        return True
    x, y, z = origin
    tx, ty, tz = target
    if z != tz or abs(x - tx) != 1 or abs(y - ty) != 1:
        return False
    # The client can run diagonally on this flat survey floor. Require both
    # directed orthogonal routes so a diagonal cannot cut a blocked corner.
    return all(
        corner in outgoing and target in geometry.outgoing.get(corner, ())
        for corner in ((x, ty, z), (tx, y, z))
    )


def record_landing(store, account_id, generation, character_id, path):
    """Accept one ordered survey stop from a committed player walking request."""
    if len(path) < 2 or path[-1] not in LANDINGS:
        return []
    endpoint = path[-1]
    geometry, exact = exploration_geometry(MAP)
    if not exact or any(
        not _walk_edge(geometry, origin, target)
        for origin, target in zip(path, path[1:])
    ):
        return []

    with store.connection() as db:
        # Publish the survey together with the 1409 handoff. A staged profile
        # and ordinary walking on the modern route are insufficient.
        if (
            db.execute(
                "SELECT 1 FROM mission_toolkit_active WHERE profile_id=%s", (PROFILE,)
            ).fetchone()
            is None
        ):
            return []
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character_id, selected=True)
        actual = store.character(account_id, character_id, db)
        journal = storage.load_locked(db, character_id)
        if (
            actual["level"] < 120
            or (actual["map_id"], actual["instance_id"]) != (MAP, 0)
            or tuple(actual[axis] for axis in "xyz") != endpoint
            or QUEST in journal["completed"]
        ):
            return []
        _idle(db, character_id, store.now())

        recorded = _receipts(db, character_id)
        step = len(recorded)
        if recorded != dict(zip(RECEIPTS[:step], map(_payload, CHECKPOINTS[:step]))):
            return []
        if endpoint == REGISTRY:
            if step < len(CHECKPOINTS) or QUEST not in journal["running"]:
                return []
            return _settle(db, store, actual, OBJECTIVE)
        if step < len(CHECKPOINTS) and endpoint == CHECKPOINTS[step]:
            if not storage.record_event(
                db, character_id, RECEIPTS[step], _payload(endpoint)
            ):
                return []
            packets = [information(GUIDANCE[step])]
            if step == len(CHECKPOINTS) - 1 and QUEST not in journal["running"]:
                packets.extend(_settle(db, store, actual, PREDECESSOR))
                if QUEST not in storage.load_locked(db, character_id)["running"]:
                    raise ValueError(
                        "The village survey's royal mission offer is unavailable"
                    )
            return packets
    return []


def handle(session, scene_path):
    """Run after the normal World dispatcher has accepted the movement."""
    state, runtime = session.state, session.runtime
    if state.character["instance_id"] or len(scene_path) < 2:
        return
    endpoint = tuple(scene_path[-1][axis] for axis in "xyz")
    if endpoint not in LANDINGS or session.environment_blocked():
        return
    path = [tuple(cell[axis] for axis in "xyz") for cell in scene_path]
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        packets = record_landing(
            runtime.STORE,
            state.account_id,
            state.generation,
            state.character["id"],
            path,
        )
    if packets:
        session.publish_settled_quest_packets(packets)
