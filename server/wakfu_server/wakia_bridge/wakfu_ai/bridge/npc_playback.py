"""Short native animations on World delivery of server-controlled NPC actions."""

import struct

from wakfu_server.combat_effective_control import effective_server_controlled
from wakfu_server.combat_property_stack import add_property
from wakfu_server.combat_property_wire import _current_counts, fight_property_payload
from wakfu_server.combat_wire import actor_state
from wakfu_server.combat_world_refresh import actor_refresh


def _spell_refresh(actor, source, *, queued_fight_id=None):
    def profile():
        from wakfu_server.combat_ordinary_authority import native_property_catalog

        counts = {}
        for identity in native_property_catalog()["npc"][str(source["ref"])][
            "world_properties"
        ]:
            add_property(counts, identity)
        return counts

    # eHQ.pTI (87) suppresses aVm's spell gesture, not aVo's individual
    # effects. Format 27 replaces the complete world property manager.
    counts = _current_counts(
        actor, "native_world_property_counts", "native_world_properties", profile
    )
    if not counts.get(87):
        counts[87] = 1
    world = fight_property_payload(counts)
    if (
        queued_fight_id is not None
        and getattr(actor, "native_fight_property_counts", None) is not None
    ):
        # A pending START or recovery snapshot can run after an immediate
        # refresh. Queue both complete populations before the cast instead.
        fight = _current_counts(
            actor,
            "native_fight_property_counts",
            "native_fight_properties",
            lambda: None,
        )
        snapshot = b"\x1a" + world + fight_property_payload(fight)
        return (
            (12873, actor_state(12873, queued_fight_id, actor.id, snapshot)),
            (13420, struct.pack(">i", queued_fight_id)),
        )
    return (actor_refresh(actor.id, b"\x1b" + world),)


def _npc_source(native, actor_id):
    fight = native.fight
    actor = fight.actors.get(actor_id)
    factory = getattr(native, "expiration_runtime_factory", None)
    if (
        factory is None
        or actor is None
        or actor.controlled
        or actor is not fight.current
        or actor_id in getattr(factory, "characters", {})
        or not effective_server_controlled(fight, actor)
    ):
        return None
    properties = getattr(actor, "native_fight_properties", None) or ()
    counts = getattr(actor, "native_fight_property_counts", None) or {}
    if any(key in properties or counts.get(key) for key in (5, 18)):
        return None
    source = getattr(factory, "monsters", {}).get(actor_id) or getattr(
        actor, "native_summon_source", None
    )
    if isinstance(source, dict) and type(source.get("ref")) is int:
        return source
    return None


def unchanged_bystander(actor, previous, stats, old_stats, snapshots):
    """Compare full native wire state, including the separate world PB."""
    if (
        actor.id != previous.id
        or actor.controlled
        or previous.controlled
        or actor.hp <= 0
        or previous.hp <= 0
        or type(stats) is not bytes
        or stats[:1] != b"\x02"
        or stats != old_stats
        or len(snapshots) != 2
        or snapshots[0][:1] != b"\x28"
    ):
        return False
    from wakfu_server.combat_property_wire import actor_property_snapshot

    # Format 2 alone cannot prove equality of world properties. A legacy
    # actor without readable counters still needs its complete refresh.
    try:
        return actor_property_snapshot(old_stats, previous) == snapshots[1]
    except (KeyError, TypeError, ValueError, AttributeError):
        return False


def _retained_state_group(fight, payload):
    """Recognize a cvY observation of a state group already owned by Qf."""
    from wakfu_server.combat_effect_removal import _identity_fields

    try:
        fields = _identity_fields(payload, integer_fields=(1, 3))
        uid, reference = fields[1], fields[3]
        row = fight.native_owned_group_effects[uid]
        record = fight.native_retained_records[uid]
        parent = row["state_uid"]
        return (
            0 < uid < 2**63
            and 0 < reference < 2**31
            and type(parent) is int
            and parent > 0
            and row["uid"] == record["uid"] == uid
            and row["effect_class"] == record["effect_class"] == 330
            and record["container_kind"] == "state"
            and record["owner_uid"] == parent
            and row["invocation"]["reference"] == record["generic_effect"] == reference
            and row["payload"] == payload.hex()
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def _retired_mover_area(native, actor_id, body, following):
    """Match aTW's area ID to the mover's adjacent eYQ unapplication."""
    from wakfu_server.combat_effect_removal import _identity_fields

    if len(body) != 20 or following is None:
        return False
    action, parent, area = struct.unpack_from(">iiq", body, 4)
    opcode, removal = following
    areas = getattr(native.fight, "native_effect_areas", None)
    if (
        action != native.action_id
        or parent != -1
        or area <= 0
        or not isinstance(areas, dict)
        or area in areas
        or opcode != 13560
        or not isinstance(removal, bytes)
        or len(removal) <= 34
        or removal[:12] != body[:12]
        or struct.unpack_from(">ih", removal, 12) != (314, len(removal) - 34)
    ):
        return False
    target, uid = struct.unpack_from(">qq", removal, len(removal) - 16)
    if target != actor_id or uid <= 0:
        return False
    try:
        messages = {}
        fields = _identity_fields(removal[18:-16], messages=messages)
        extra = _identity_fields(messages[8], integer_fields=(17, 21))
        return (
            fields[1] == uid
            and fields[6] == fields[7] == (actor_id & ((1 << 64) - 1))
            and extra[17] == 0
            and extra[21] == area
        )
    except (KeyError, ValueError):
        return False


def can_compare_walk_bystanders(native, actor_id, packets):
    """Admit a plain walk or one retained border marker on the mover alone."""
    fight = native.fight
    if (
        len(packets) not in (2, 3)
        or packets[0][0] != 13624
        or packets[-1] != (13420, struct.pack(">i", fight.id))
    ):
        return False
    if len(packets) == 2:
        return True

    # eXE.c is empty. An unexecuted, area-owned once marker registers
    # only on the mover's Qf. Keep the marker itself and all mover updates.
    from wakfu_server.combat_border_policy import VERIFIED
    from wakfu_server.combat_effect_removal import _identity_fields

    opcode, body = packets[1]
    walk = packets[0][1]
    if (
        opcode != 12613
        or type(body) is not bytes
        or len(body) <= 19
        or type(walk) is not bytes
        or len(walk) < 22
        or struct.unpack_from(">iiiq", walk)
        != (fight.id, native.action_id - 1, -1, actor_id)
        or struct.unpack_from(">iiiBih", body)
        != (fight.id, native.action_id, -1, 0, 400, len(body) - 19)
    ):
        return False
    try:
        payload = body[19:]
        fields = _identity_fields(payload, integer_fields=(1, 2, 3, 4, 6, 7, 9, 10))
        uid, reference = fields[1], fields[3]
        source = fight.owned_stat_effects[uid]
        record = fight.native_retained_records[uid]
        area_id = record["container_id"]
        area = fight.native_effect_areas[area_id]
        return (
            0 < uid < 1 << 63
            and uid == fields[2] == source["uid"] == record["uid"]
            and fields[4] == 0
            and fields[9] == 3
            and fields[7] == (actor_id & ((1 << 64) - 1))
            and fields[6] == fields[10] == (area_id & ((1 << 64) - 1))
            and area_id == source["caster_id"] == area["uid"]
            and source["target_id"]
            == record["target_id"]
            == record["manager_id"]
            == actor_id
            and source["family"] == "eXE"
            and source["stat_id"] is None
            and source["actual"] == 0
            and source["payload"] == payload.hex()
            and source["effect_class"] == record["effect_class"] == 400
            and record["container_kind"] == "effect_area"
            and area["native_area_contract"] == "faP"
            and VERIFIED[area["reference"]][2] == reference == record["generic_effect"]
            and uid in area["child_effect_uids"][str(actor_id)]
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def project_walk(native, actor_id, packets, *, redundant=()):
    """Project before allocation, retaining post-walk effects in their FIFO group."""
    if (
        len(packets) < 2
        or packets[0][0] != 13624
        or _npc_source(native, actor_id) is None
    ):
        return packets
    from .npc_movement import project_move

    # NativeOracle.preview may append area events or tackle costs after
    # the path. Never split an interrupted move, a displacement, or a new
    # action. Keep effects with the arrival callback when one is needed.
    fid = struct.pack(">i", native.fight.id)
    callbacks = False
    require_arrival = False
    for index, (opcode, payload) in enumerate(packets[1:], 1):
        if opcode == 13420:
            if payload != fid:
                return packets
            fence = index
            break
        if not isinstance(payload, bytes) or len(payload) < 12 or payload[:4] != fid:
            return packets
        if opcode == 13726:
            following = packets[index + 1] if index + 1 < len(packets) else None
            if not _retired_mover_area(native, actor_id, payload, following):
                return packets
            # Preserve aUY's arrival before aTW retires the old area.
            require_arrival = True
        elif opcode == 13497:
            if len(payload) <= 18:
                return packets
            action, parent, family, length = struct.unpack_from(">iiih", payload, 4)
            if (
                action != native.action_id
                or parent != -1
                or length != len(payload) - 18
            ):
                return packets
            if family == 330 and _retained_state_group(native.fight, payload[18:]):
                # aTR registers eYg without executing its children. Finish
                # facing and aura refresh before this group and its siblings.
                require_arrival = True
            elif family != 316:  # eZF aura exit
                return packets
        elif opcode not in (12613, 13560):
            return packets
        callbacks = True
    else:
        return packets
    projected = project_move(
        native, packets[0][1], with_effects=callbacks, require_arrival=require_arrival
    )
    if len(projected) == 1:
        return packets
    if redundant and can_compare_walk_bystanders(
        native, actor_id, packets[: fence + 1]
    ):
        # Recheck after serialization and filter only beyond the first fence.
        packets = tuple(
            p for i, p in enumerate(packets) if i <= fence or i not in redundant
        )
    if callbacks and projected[-1][0] == 13494:
        # No STANDARD tail. Let the whole walk and all its effects finish
        # together before publishing the separate final orientation.
        return (projected[0], *packets[1:fence], *projected[1:], *packets[fence:])
    return (*projected, *packets[1:])


def _keep_fast_cast(body, fight_id, actor_id):
    # 13046 is immediate. An older 12873 still in the client's FIFO may
    # replace world counters *after* it. Preserve both full PB populations
    # in their original frame, changing only the gesture property.
    if len(body) < 21 or body[14:16] != b"\x1a\x01":
        return body
    if struct.unpack_from(">iqh", body) != (fight_id, actor_id, len(body) - 14):
        return body
    count = struct.unpack_from(">H", body, 16)[0]
    end = 18 + 2 * count
    if end + 3 > len(body) or body[end] != 1:
        return body
    if end + 3 + 2 * struct.unpack_from(">H", body, end + 1)[0] != len(body):
        return body
    if len(dict(struct.iter_unpack(">bb", body[end + 3 :]))) * 2 != len(body) - end - 3:
        return body
    world = dict(struct.iter_unpack(">bb", body[18:end]))
    if len(world) != count or world.get(87):
        return body
    world[87] = 1
    snapshot = b"\x1a" + fight_property_payload(world) + body[end:]
    return body[:12] + struct.pack(">h", len(snapshot)) + snapshot


def project_packets(native, actor_id, packets, *, before=None):
    """Match the adjacent native cast and notification after ID allocation."""
    if any(op == 12727 for op, _ in packets):
        from .npc_retirement import project_retirements

        packets = project_retirements(native, packets)
    if not any(op in (12588, 13624) for op, _ in packets):
        return packets
    # The spell gesture belongs to the caster at dispatch. A self-sacrifice
    # can retire it and advance the timeline within this same commit.
    caster_runtime = native
    if before is not None and any(op == 12588 for op, _ in packets):
        if before.fight.id != native.fight.id:
            return packets
        caster_runtime = before
    source = _npc_source(caster_runtime, actor_id)
    if source is None:
        return packets
    out = []
    for index, (opcode, body) in enumerate(packets):
        if opcode == 12873:
            body = _keep_fast_cast(body, native.fight.id, actor_id)
        if opcode == 12588 and index + 1 < len(packets) and len(body) == 50:
            fid, action, _, caster = struct.unpack_from(">iiiq", body)
            next_op, notice = packets[index + 1]
            if (
                fid == native.fight.id
                and caster == actor_id
                and next_op == 12678
                and len(notice) == 50
                and body[:4] == notice[:4]
                and body[8:20] == notice[8:20]
                and action > 0
                and struct.unpack_from(">i", notice, 4)[0] == action + 1
                and body[20:34] == notice[26:40]
                and body[-10:] == notice[-10:]
            ):
                try:
                    boundary = index == 0 or packets[index - 1] == (13420, body[:4])
                    out.extend(
                        _spell_refresh(
                            caster_runtime.fight.current,
                            source,
                            queued_fight_id=fid
                            if before is not None and boundary
                            else None,
                        )
                    )
                except (KeyError, ValueError, TypeError):
                    # Unknown legacy counters must never clear a live property.
                    pass
        out.append((opcode, body))
    return tuple(out)
