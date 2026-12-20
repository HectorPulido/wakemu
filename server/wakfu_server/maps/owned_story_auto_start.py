"""Queue normal combat admission for explicitly declared owned ambush rooms."""

import struct

# Retain the published controllers and the owner's existing story receipts.
# Only these reviewed encounters may use their original prerequisites to
# start a battle without a sword click. Never infer this from a map alone.
_RETAINED_ENCOUNTERS = {
    "zinit-reef-980": (
        "182ceb4b09fb99a01fb74ae18d62d2277dd4cfcbb7c37819928d28ea9a4722c3",
        "room_admission",
        (1, 2, 3),
    ),
    "pandora-security-corridor-841": (
        "bfc78bf6ecad0b375d82e09083d2c4a6ee752fc310b97612b4192c967a6025a7",
        "room_victory",
        (1,),
    ),
    "osamosa-throne-challenge-1287": (
        "6d64369c914cc9f779c9bb0b1db96b882146c45d859e65cc9ca87e6aebfe06b7",
        "room_victory",
        (1,),
    ),
}


def _retained_encounter_policy(selected):
    """Reuse the trigger receipts that already unlock each original group."""
    retained = _RETAINED_ENCOUNTERS.get(selected.get("id"))
    if retained is None:
        return None
    from wakfu_server import owned_story_controller as controller

    digest, kind, orders = retained
    if controller._digest(selected) != digest:
        return None
    # Voyage events 15993, 16008 and 15999 use admission steps. The corridor
    # and throne room forbid manual fights and use the victory prerequisites.
    # Only the prerequisites are used here. Combat still owns the victory.
    return {
        "schema": "owned-room-auto-start-v2",
        "rooms": [
            {
                "room_order": step["reference"],
                "requires": list(step["requires"]),
                "evidence": step["evidence"],
            }
            for step in selected["steps"]
            if step["kind"] == kind and step["reference"] in orders
        ],
    }


# Retained versions of these exact rooms require a fresh accepted speaker action
# for a retry. The original story profile and its durable receipts stay valid.
_RETRY_SPEAKERS = {
    ("bilbyza-raft-557", 1): ("bilbyza-raft-557-dj-request", 2502),
}


def _last_attempt_status(db, instance_id, room_order):
    latest = db.execute(
        "SELECT status FROM dungeon_room_encounters WHERE instance_id=%s "
        "AND room_order=%s AND encounter_scope='main' ORDER BY fight_id DESC LIMIT 1",
        (instance_id, room_order),
    ).fetchone()
    return latest["status"] if latest is not None else None


def _retry_available(db, instance_id, room_order):
    return _last_attempt_status(db, instance_id, room_order) in ("defeat", "aborted")


def retry_speaker_visible(db, instance_id, profile, *, visible, running):
    """Override once-only visibility only for an opted-in, retryable speaker."""
    for (controller_id, room_order), (profile_id, _) in _RETRY_SPEAKERS.items():
        if (controller_id, profile_id) == (profile["controller_id"], profile["id"]):
            return running and (
                visible or _retry_available(db, instance_id, room_order)
            )
    return visible


def declaration(selected):
    value = selected.get("automatic_room_start")
    if value is None:
        return _retained_encounter_policy(selected)
    if value.get("schema") == "owned-room-auto-start-v2":
        if (
            set(value) != {"schema", "rooms"}
            or not isinstance(value["rooms"], list)
            or not value["rooms"]
        ):
            raise ValueError("Owned multi-stage ambush lacks explicit rooms")
        orders = set()
        for row in value["rooms"]:
            checked = declaration(
                dict(
                    selected,
                    automatic_room_start=dict(row, schema="owned-room-auto-start-v1"),
                )
            )
            if checked["room_order"] in orders:
                raise ValueError("Duplicate automatic owned room")
            orders.add(checked["room_order"])
        return value
    if (
        type(value) is not dict
        or set(value) != {"schema", "room_order", "requires", "evidence"}
        or value.get("schema") != "owned-room-auto-start-v1"
        or type(value.get("room_order")) is not int
        or value["room_order"] <= 0
        or not isinstance(value.get("requires"), list)
        or not value["requires"]
        or any(type(step) is not str or not step for step in value["requires"])
        or len(set(value["requires"])) != len(value["requires"])
        or not set(value["requires"]) <= {step["id"] for step in selected["steps"]}
        or not value.get("evidence")
    ):
        raise ValueError("Owned ambush lacks explicit room prerequisites")
    return value


def requirements(selected, room_order):
    value = declaration(selected)
    if value is None:
        return None
    rows = value["rooms"] if value["schema"] == "owned-room-auto-start-v2" else [value]
    return next((row for row in rows if row["room_order"] == room_order), None)


def room_ready(selected, policy, completed):
    """An offered scene or a settled story defeat owns the room frontier."""
    from wakfu_server import owned_story_controller as controller

    return (
        policy is not None
        and set(policy["requires"]) <= completed
        and controller.pending_callback_step(selected, completed) is None
        and not any(
            step["kind"] == "room_defeat"
            and step["reference"] == policy["room_order"]
            and step["id"] in completed
            for step in selected["steps"]
        )
    )


def ready_room_orders(configuration, character):
    """Use the pinned room cells to observe actual exploration readiness."""
    if character["map_id"] != configuration["topology"]["asset_map_id"]:
        return ()
    pose = tuple(character[key] for key in ("x", "y", "z"))
    return tuple(
        room["order"]
        for room in configuration["topology"]["rooms"]
        if pose in set(map(tuple, room["cells"]))
    )


def _identity(character, group_id):
    return (character["id"], character["instance_id"], group_id)


def _pose(character):
    return tuple(character[key] for key in ("map_id", "x", "y", "z"))


def rejected_placement(state):
    """Let the player move before repeating a failed automatic placement."""
    state.connection.owned_story_failed_placement = (
        _identity(state.character, state.selected_group["key"][2]),
        _pose(state.character),
    )


def retry_position(connection, character):
    failed = getattr(connection, "owned_story_failed_placement", None)
    if failed is None:
        return None
    identity, pose = failed
    if identity[:2] != (character["id"], character["instance_id"]) or pose != _pose(
        character
    ):
        connection.owned_story_failed_placement = None
        return None
    return failed


def deck_retry_position(connection, character):
    waiting = getattr(connection, "owned_story_deck_retry", None)
    if waiting is None or waiting[0][:2] != (character["id"], character["instance_id"]):
        return None
    return _pose(character)


def _adjacent(player, actor):
    return (
        actor["z"] == player["z"]
        and abs(actor["x"] - player["x"]) + abs(actor["y"] - player["y"]) == 1
    )


def _attack_body(actor):
    return struct.pack(">qiihB", actor["id"], actor["x"], actor["y"], actor["z"], 0)


def _approached_for_retry(session, row):
    """Let the owner recover and re-engage by walking up to a live enemy."""
    state, runtime = session.state, session.runtime
    connection, player = state.connection, state.character
    identity = _identity(player, row["group_id"])
    waiting = getattr(connection, "owned_story_deck_retry", None)
    pose = _pose(player)
    if waiting is None or waiting[0] != identity:
        connection.owned_story_deck_retry = (identity, pose)
        runtime.send(
            connection,
            state.service,
            674,
            runtime.wire.chat(
                dict(player, name="Guide"),
                "Rest here. When ready, walk next to an enemy to retry the battle.",
            ),
        )
        return False
    if waiting[1] == pose:
        return False
    connection.owned_story_deck_retry = (identity, pose)
    return any(_adjacent(player, actor) for actor in row["members"])


def _adjacent_request(state, group):
    waiting = getattr(state.connection, "owned_story_deck_retry", None)
    if (
        waiting is None
        or getattr(state, "opcode", None) != 13130
        or getattr(state, "route", None) != 3
        or getattr(state, "owned_story_ambush_admission", None) is not None
        or not state.generation
        or state.account_id != state.character["account_id"]
        or state.character.get("hp", 0) <= 0
    ):
        return False
    player, group_id = state.character, group["group_id"]
    return (
        tuple(group["key"]) == (player["map_id"], player["instance_id"], group_id)
        and waiting == (_identity(player, group_id), _pose(player))
        and any(
            _adjacent(player, actor) and state.body == _attack_body(actor)
            for actor in group["members"]
        )
    )


def queue_adjacent_retry(session):
    """Treat an adjacent sword click at the rest pose as fresh retry input."""
    if getattr(session.state.connection, "owned_story_deck_retry", None) is None:
        return False
    group = session.state.selected_group
    # Queue the canonical server attack. The next loop selects the group
    # again and consumes the exact one-use ticket through normal admission.
    return queue(
        session,
        dict(group, group_id=group["key"][2]),
        configuration=None,
        sword_retry=True,
    )


def queue(session, group, *, configuration, npc_reference=None, sword_retry=False):
    """Use the actual pinned spawn; the normal attack path still admits battle."""
    from wakfu_server import owned_story_controller as controller

    state, runtime = session.state, session.runtime
    if (
        group is None
        or not state.loaded
        or state.character is None
        or state.fight is not None
        or getattr(state, "combat_session", None) is not None
        or state.spectator_session is not None
        or state.pending_guardian_attack is not None
        or (sword_retry and not _adjacent_request(state, group))
    ):
        return False
    failed = retry_position(state.connection, state.character)
    if failed is not None and failed[0] == _identity(
        state.character, group["group_id"]
    ):
        return False
    with runtime.STORE.connection() as db:
        selected, completed = controller._scope(db, runtime.STORE, state.character)
        policy = declaration(selected)
        if policy is None:
            return False
        multiple = policy["schema"] == "owned-room-auto-start-v2"
        row = db.execute(
            "SELECT r.group_id,r.asset_map_id,g.members,g.status,r.room_order FROM dungeon_room_spawn_receipts r "
            "JOIN combat_groups g ON g.map_id=r.asset_map_id AND g.instance_id=r.instance_id AND g.group_id=r.group_id "
            + (
                "WHERE r.instance_id=%s AND r.group_id=%s"
                if multiple
                else "WHERE r.instance_id=%s AND r.room_order=%s"
            ),
            (
                state.character["instance_id"],
                group["group_id"] if multiple else policy["room_order"],
            ),
        ).fetchone()
        if row is None or row["status"] != "available":
            return False
        policy = requirements(
            selected, row.get("room_order", None if multiple else policy["room_order"])
        )
        if not room_ready(selected, policy, completed):
            return False
        if sword_retry:
            from wakfu_server import dungeon_runtime

            _, configuration = dungeon_runtime.configuration_for_instance(
                db, state.character["instance_id"]
            )
        if policy["room_order"] not in ready_room_orders(
            configuration, state.character
        ):
            return False
        retry_speaker = _RETRY_SPEAKERS.get((selected["id"], policy["room_order"]))
        previous = _last_attempt_status(
            db, state.character["instance_id"], policy["room_order"]
        )
        if sword_retry and (previous != "defeat" or retry_speaker is not None):
            return False
        retry = previous in ("defeat", "aborted")
        if retry and retry_speaker is not None and npc_reference != retry_speaker[1]:
            return False
        if (
            row["group_id"] != group["group_id"]
            or row["asset_map_id"] != selected["map_id"]
            or tuple(row["members"]) != tuple(group["members"])
            or not row["members"]
        ):
            raise ValueError(
                "Owned automatic attack differs from its durable native group"
            )
        target = row["members"][0]
        # The durable room remains available after defeat, including on login.
        # Only the initial ambush may interrupt the player without fresh input.
        wait_for_approach = retry and retry_speaker is None and not sword_retry
    if wait_for_approach and not _approached_for_retry(session, row):
        return False
    state.connection.owned_story_deck_retry = None
    state.pending_guardian_attack = _attack_body(target)
    from wakfu_server import owned_story_ambush_admission

    owned_story_ambush_admission.issue(
        state,
        selected,
        dict(policy, schema="owned-room-auto-start-v1"),
        group,
        state.pending_guardian_attack,
    )
    return True
