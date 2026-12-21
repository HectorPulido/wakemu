"""Shorten KO playback only for irreversibly retired, server-owned summons."""

from collections import Counter
import struct

from wakfu_server.combat_native_death_status import native_is_dead
from wakfu_server.combat_pending_restoration import pending_restoration_uids
from wakfu_server.combat_property_wire import _current_counts, fight_property_payload
from wakfu_server.combat_summon_retirement import retired_summon_actor
from wakfu_server.combat_wire import actor_state


_STATUS = struct.Struct(">iiiqB")


def _property_frames(native, identity):
    fight = native.fight
    actor = fight.actors.get(identity)
    status = getattr(actor, "native_death_status", None)
    if (
        actor is None
        or actor.id != identity
        or actor.controlled is not False
        or actor.hp != 0
        or identity not in getattr(native, "_reported_deaths", ())
        or not isinstance(status, dict)
        or status.get("actor_kind") != "bje"
        or status.get("last_writer") != "owned.aTS.F.type2"
        or "pending_restoration" in status
        or native_is_dead(actor) is not True
        or not retired_summon_actor(fight, identity)
        or pending_restoration_uids(fight, identity)
    ):
        return None

    # The receipt checks KO_TIME=0, registration, removal from QI and
    # OUT_OF_PLAY. Require both actual counter maps, including signed stacks.
    def counts(domain):
        return _current_counts(
            actor,
            f"native_{domain}_property_counts",
            f"native_{domain}_properties",
            lambda: None,
        )

    properties = counts("fight")
    if properties.get(12) or properties.get(19):
        return None
    header = b"\x1a" + fight_property_payload(counts("world"))

    def snapshot(values):
        blob = header + fight_property_payload(values)
        return 12873, actor_state(12873, fight.id, identity, blob)

    # aTS.a skips AnimKO-Debut on FIGHT property 19. Its state-0 completion
    # still marks the timeline OFF_PLAY. Restore before the state-2 callback.
    return snapshot({**properties, 19: 1}), snapshot(properties)


def project_retirements(native, packets):
    """Keep both allocated 12727 actions and bracket only an isolated KO."""
    packets = tuple(packets)
    deaths = {}
    for index, (opcode, body) in enumerate(packets):
        if opcode == 12727:
            if not isinstance(body, bytes) or len(body) != _STATUS.size:
                return packets
            deaths[index] = _STATUS.unpack(body)
    occurrences = Counter(status[3] for status in deaths.values())
    insertions = {}
    for index, (fid, action, parent, identity, state) in deaths.items():
        if (
            state != 0
            or fid != native.fight.id
            or parent != -1
            or action <= 0
            or not identity
            or occurrences[identity] != 2
            or deaths.get(index + 1) != (fid, action + 1, -1, identity, 2)
            or index + 2 >= len(packets)
            or packets[index + 2] != (13420, struct.pack(">i", fid))
        ):
            continue
        try:
            frames = _property_frames(native, identity)
        except (AttributeError, KeyError, TypeError, ValueError):
            # Incomplete legacy checkpoints retain the original playback.
            continue
        if frames is not None:
            insertions[index], insertions[index + 1] = frames
    if not insertions:
        return packets
    out = []
    for index, packet in enumerate(packets):
        if index in insertions:
            out.append(insertions[index])
        out.append(packet)
    return tuple(out)
