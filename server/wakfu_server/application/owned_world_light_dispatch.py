"""Owner-only native carried light for the School's timed labyrinth."""

import struct


def _visual(character, program):
    if (
        not character
        or character.get("map_id") != 1027
        or not character.get("instance_id")
        or not program
        or program.get("stage") != "active"
    ):
        return None
    # Installed 4084 starts at level one. Only its two class-400 light
    # roots are visual. Never grant the carrier or run its other effects.
    level = 1 + program["light"]
    return (character["id"], character["instance_id"], 174084 if level < 5 else 174085)


def sync(session, program=None):
    state, runtime = session.state, session.runtime
    before = getattr(state.connection, "owned_labyrinth_light", None)
    after = _visual(state.character, program)
    if before == after:
        return
    from wakfu_server import consumable_visual_wire as visuals

    def allocate():
        return next(runtime.LOCAL_WORLD_ACTIONS)

    packets = []
    for visual, encode in ((before, visuals._remove), (after, visuals._apply)):
        if visual is None:
            continue
        actor, _instance, root = visual
        # Keep this owner-local runner distinct from item/buff UIDs. The
        # server owns expiry, including time extensions from later lamps.
        uid = (3 << 61) | root
        level = 1 if root == 174084 else 5
        entry = (uid, 4084, level, -1, None, root)
        packets.append(encode(actor, uid, entry, allocate))
    packets.append((13420, struct.pack(">i", -1)))
    runtime.send_batch(state.connection, state.service, packets)
    state.connection.owned_labyrinth_light = after


def leave(session):
    state = session.state
    if (state.character or {}).get("map_id") == 1027:
        sync(session)
        state.connection.owned_object_trial_ready = None
