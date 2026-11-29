"""An owner-specific rift crossing on the mirrored installed walkable floor."""

from uuid import uuid4

PAST = 922
PRESENT = 923
APPROACH = (-2, -6, 10)
THRESHOLD = (-3, -6, 10)
ARRIVE = (-2, -6, 10)
APPROACH_EVENT = 24514853
CROSS_EVENT = 24524854


def ending(path):
    if len(path) < 2:
        return None
    previous, current = path[-2:]
    if previous == APPROACH and current == THRESHOLD:
        return CROSS_EVENT
    if previous != APPROACH and current == APPROACH:
        return APPROACH_EVENT
    return None


def settle(store, account_id, generation, owner, event):
    """Use an already accepted walking path. Recheck its committed endpoint."""
    from wakfu_server import mission_transport
    from wakfu_server.achievements import mission_toolkit, storage
    from wakfu_server.simple_item_actions import _idle

    if event not in (APPROACH_EVENT, CROSS_EVENT):
        return None, ()
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, owner["id"], selected=True)
        actual = store.character(account_id, owner["id"], db)
        target_pose = APPROACH if event == APPROACH_EVENT else THRESHOLD
        if (
            actual["map_id"] != PAST
            or actual["instance_id"] != 0
            or tuple(actual[key] for key in ("x", "y", "z")) != target_pose
        ):
            return None, ()
        phase = storage.load_locked(db, actual["id"])
        if event == APPROACH_EVENT:
            if 2451 not in phase["running"]:
                return None, ()
        elif (
            2452 not in phase["running"]
            or 2451 not in phase["completed"]
            or actual["level"] < 160
        ):
            return None, ()
        _idle(db, actual["id"], store.now())
        packets = mission_toolkit.settle(
            db,
            store,
            actual,
            token=f"xelorium-rift-walking:{uuid4().hex}",
            kind="world_walk_checkpoint",
            reference=event,
        )
        if event == APPROACH_EVENT:
            if packets:
                from wakfu_server.ecology_feedback import information

                packets.append(
                    information(
                        "The time rift is ahead. Step one tile toward it to cross."
                    )
                )
            return None, packets
        phase = storage.load_locked(db, actual["id"])
        if 2452 not in phase["completed"] or 4854 not in phase["objectives"]:
            raise ValueError("The rift crossing did not settle its actual objective")
        x, y, z = ARRIVE
        destination = dict(map_id=PRESENT, instance_id=0, x=x, y=y, z=z, direction=5)
        saved, arrivals = mission_transport.public_transition_locked(
            db, store, account_id, generation, actual, destination
        )
        return saved, packets + arrivals


def handle(session, scene_path):
    state, runtime = session.state, session.runtime
    if (
        state.character["map_id"] != PAST
        or state.character.get("instance_id", 0)
        or session.environment_blocked()
    ):
        return False
    event = ending([tuple(cell[key] for key in ("x", "y", "z")) for cell in scene_path])
    if event is None:
        return False
    with runtime.POSITIONS.account_barrier(state.account_id):
        runtime.flush_positions(
            account_id=state.account_id,
            generation=state.generation,
            character_id=state.character["id"],
        )
        saved, packets = settle(
            runtime.STORE, state.account_id, state.generation, state.character, event
        )
    if saved is not None:
        session.publish_public_transport(
            {"direction": saved["direction"]}, saved, generic_route=True
        )
    if packets:
        session.publish_settled_quest_packets(packets)
    return saved is not None
