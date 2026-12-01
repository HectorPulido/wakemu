"""Native FightReport12755 and normal fight completion from own state.

This report accepts committed local XP/kamas receipts and generates no loot. It preserves real participant
identity and does not copy official result, reward or fight instance data.
"""

from wakfu_server.character_levels import MAX_CHARACTER_LEVEL
import struct
from wakfu_server.wire import proto_field


def _number(field, value):
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise ValueError("Invalid report integer")
    return proto_field(field << 3, value if value >= 0 else value + 2**64)


def _message(field, value):
    return proto_field((field << 3) | 2, value)


def _loots(rows, *, field=7):
    """Encode committed FightLoot entries; item instances travel separately."""
    if not isinstance(rows, (list, tuple)):
        raise ValueError("Invalid committed loot list")
    output = bytearray()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Invalid committed loot entry")
        reference, quantity = row.get("reference"), row.get("quantity")
        purse, pvp = row.get("is_purse_loot", False), row.get("is_pvp_loot", False)
        if (
            type(reference) is not int
            or not 0 < reference < 2**31
            or type(quantity) is not int
            or not 1 <= quantity <= 32767
            or type(purse) is not bool
            or type(pvp) is not bool
        ):
            raise ValueError("Invalid native committed loot fields")
        output.extend(
            _message(
                field,
                _number(1, reference)
                + _number(2, quantity)
                + _number(3, int(purse))
                + _number(4, int(pvp)),
            )
        )
    return bytes(output)


def _player(actor, metadata):
    from wakfu_server.breed_resources import playable_breeds

    name = metadata.get("name")
    account = metadata.get("account_id")
    breed = metadata.get("breed")
    if (
        not isinstance(name, str)
        or not name
        or type(account) is not int
        or account <= 0
        or type(breed) is not int
        or breed not in playable_breeds()
        or type(metadata.get("is_male")) is not bool
    ):
        raise ValueError("Invalid own player report identity")
    kamas = metadata.get("gained_kamas", 0)
    if type(kamas) is not int or not 0 <= kamas < 2**31:
        raise ValueError("Invalid committed kama reward")
    xp = b""
    info = metadata.get("xp_info")
    if info is not None:
        from wakfu_server.progression import level_xp

        if not isinstance(info, dict) or set(info) != {
            "end_xp",
            "won_xp",
            "start_level",
            "end_level",
        }:
            raise ValueError("Invalid committed XP receipt")
        end, won = info["end_xp"], info["won_xp"]
        start_level, end_level = info["start_level"], info["end_level"]
        if (
            type(end) is not int
            or type(won) is not int
            or not 0 <= won <= end < 2**63
            or not 1 <= start_level <= end_level <= MAX_CHARACTER_LEVEL
        ):
            raise ValueError("Invalid committed XP totals")
        if end < level_xp(end_level) or end - won < level_xp(start_level):
            raise ValueError("Reward XP is below its native level threshold")
        xp = _message(
            8,
            _number(1, end)
            + _number(2, won)
            + _number(5, start_level)
            + _number(6, end_level),
        )
    return (
        _number(1, actor.id)
        + _number(2, account)
        + _message(3, name.encode("utf-8"))
        + _number(4, breed)
        + _number(5, int(metadata["is_male"]))
        + _number(6, int(metadata.get("is_hero", False)))
        + _loots(metadata.get("loots", ()))
        + xp
        + _number(9, kamas)
        + _number(10, int(actor.hp == 0))
    )


def _monster(actor, metadata):
    from wakfu_server.monsters import reference

    breed = metadata.get("ref")
    reference(breed)
    output = _number(1, actor.id) + _number(3, breed) + _number(6, 1)
    account = metadata.get("owner_account_id")
    if account is not None:
        if type(account) is not int or account <= 0:
            raise ValueError("Invalid companion report owner")
        output += _number(2, account)
        output += _loots(metadata.get("loots", ()), field=4)
        info = metadata.get("xp_info")
        if info is not None:
            from wakfu_server.characters.companions import level_for_xp

            end, won = info["end_xp"], info["won_xp"]
            start_level, end_level = info["start_level"], info["end_level"]
            if (
                type(end) is not int
                or type(won) is not int
                or not 0 <= won <= end < 2**63
                or start_level != level_for_xp(end - won)
                or end_level != level_for_xp(end)
            ):
                raise ValueError("Invalid committed companion XP receipt")
            output += _message(
                5,
                _number(1, end)
                + _number(2, won)
                + _number(5, start_level)
                + _number(6, end_level),
            )
    return output


def fight_report(
    fight, metadata, *, duration_ms, fight_instance_id, initiator_id, fight_model=2
):
    if (
        fight.phase != "finished"
        or fight.winner not in (0, 1)
        or set(metadata) != set(fight.actors)
    ):
        raise ValueError("Report requires a finished own fight and exact participants")
    if (
        type(duration_ms) is not int
        or not 0 <= duration_ms < 2**63
        or type(fight_instance_id) is not int
        or fight_instance_id <= 0
        or fight_model not in (2, 14, 71)
    ):
        raise ValueError("Invalid report duration, instance or model")
    if initiator_id not in fight.actors:
        raise ValueError("Fight initiator is not a participant")
    initiator_team = fight.actors[initiator_id].team
    teams = {0: _number(1, 0), 1: _number(1, 1)}
    for actor in fight.actors.values():
        record = metadata[actor.id]
        if record.get("kind") == "player":
            if not actor.controlled or record.get("account_id") != actor.owner_id:
                raise ValueError("Player report does not match controller ownership")
            teams[actor.team] += _message(2, _player(actor, record))
        elif record.get("kind") == "monster":
            teams[actor.team] += _message(3, _monster(actor, record))
        else:
            raise ValueError("Unknown report participant kind")
    return (
        _number(1, fight.id)
        + _number(2, duration_ms)
        + _number(3, max(actor.turn_count for actor in fight.actors.values()))
        + _number(4, fight.winner)
        + _message(5, teams[initiator_team])
        + _message(6, teams[1 - initiator_team])
        + _number(7, initiator_id)
        + _number(8, fight_model)
        + _number(14, fight_instance_id)
    )


def finish_messages(
    runtime, metadata, *, duration_ms, fight_instance_id, initiator_id, fight_model=2
):
    """Queue cvJ report before cvF closes the native fight action owner.

    Runtime caller waits for matching12925 before restoring exploration state.
    """
    fight = runtime.fight
    report = fight_report(
        fight,
        metadata,
        duration_ms=duration_ms,
        fight_instance_id=fight_instance_id,
        initiator_id=initiator_id,
        fight_model=fight_model,
    )
    runtime.awaiting_ack = None
    runtime.pending = []
    # cju queues aUI on the live fight action owner. aUH terminal cleanup
    # removes that owner (aUb.Af) and sends12925; enqueue the report first.
    return [(12755, runtime._prefix() + report), terminal_event(runtime)]


def terminal_event(runtime):
    """Build the native normal cvF/12238 end packet without a private report.

    Spectators need the same terminal UI cleanup as participants, but must not
    receive 12755 or any owner's settlement packets. This is the exact normal
    `huN=false` body assembled by `finish_messages`.
    """
    fight = getattr(runtime, "fight", None)
    if (
        fight is None
        or fight.phase != "finished"
        or fight.winner not in (0, 1)
        or not callable(getattr(runtime, "_prefix", None))
    ):
        raise ValueError("Native terminal event requires a resolved fight")
    from .combat_snapshot_actor_visibility import hidden_snapshot_actor_ids

    # The native byte count describes client participants, not every historical
    # reinforcement kept on the server for sources and reward attribution.
    hidden = hidden_snapshot_actor_ids(fight)
    if getattr(fight, "native_flex_possession", None) is not None:
        from .combat_flex_possession import excluded_principal_record

        hidden.discard(excluded_principal_record(fight).actor_id)
    visible = [actor for actor in fight.actors.values() if actor.id not in hidden]
    winners = [actor.id for actor in visible if actor.team == fight.winner]
    losers = [actor.id for actor in visible if actor.team != fight.winner]
    if max(len(winners), len(losers)) > 127:
        raise ValueError("Too many result participants")
    body = runtime._prefix() + b"\x00"
    for identities in (winners, losers, []):
        body += struct.pack(">b", len(identities)) + b"".join(
            struct.pack(">q", identity) for identity in identities
        )
    return 12238, body


def continuation(fight_id, body):
    """coQ12925: matching fight ID and aUH.huO loss flag (not spectator)."""
    if len(body) != 5:
        raise ValueError("Invalid fight continuation")
    identity, flag = struct.unpack(">iB", body)
    if identity != fight_id or flag not in (0, 1):
        raise ValueError("Foreign fight continuation")
    return bool(flag)


def outside_fight_updates(fight):
    """format17/FOR_PHOENIX consists only of i32fightID; native serializer."""
    from .combat_world_refresh import actor_refresh

    return [
        actor_refresh(a.id, b"\x11" + struct.pack(">i", -1))
        for a in fight.actors.values()
    ]
