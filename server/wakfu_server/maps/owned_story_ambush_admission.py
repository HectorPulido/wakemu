"""One-use server queue authority preserves an authored ambush starting pose.

Ordinary attacks still approach their target. Only a pinned owned formation
that the server queued after actual readiness receipts can retain its distance.
"""

SCHEMA = "owned-story-ambush-admission-v1"


def issue(state, selected, policy, group, attack_body):
    from wakfu_server import owned_story_controller as controller

    character = state.character
    if (
        not getattr(state, "generation", None)
        or getattr(state, "account_id", None) != character["account_id"]
        or type(attack_body) is not bytes
        or state.pending_guardian_attack != attack_body
    ):
        raise ValueError("Owned ambush queue lacks its authenticated selected session")
    state.owned_story_ambush_admission = dict(
        schema=SCHEMA,
        account_id=state.account_id,
        generation=state.generation,
        owner=character["id"],
        pose={key: character[key] for key in ("map_id", "instance_id", "x", "y", "z")},
        profile_sha256=controller._digest(selected),
        group_id=group["group_id"],
        room_order=policy["room_order"],
        ready_steps=tuple(policy["requires"]),
        attack_body=attack_body,
    )


def _placement(selected, room, configuration, pose):
    """Start a forced solo challenge at its pinned arrival, even after a retry."""
    from wakfu_server import owned_story_terminal_returns as returns

    terminal = selected.get("terminal_returns")
    if (
        not terminal
        or terminal["schema"] != returns.SCHEMA
        or terminal["room_order"] != room["order"]
        or terminal["victory"] != {"kind": "recorded_entry"}
        or terminal["defeat"] != terminal["victory"]
        or not returns._automatic_solo_trial(selected, terminal)
    ):
        return pose
    route = configuration["route"]
    entry = route.get("native_npc_entry") or route.get("native_generic_entry", {}).get(
        "scripted_trial", {}
    )
    arrival = entry.get("arrival")
    if not arrival or arrival != room["anchor"] or arrival not in room["cells"]:
        raise ValueError("Owned trial lacks its pinned private arrival")
    return tuple(arrival)


def placement_character(character, placement):
    """Project coordinates only. Leave the session and its world return untouched."""
    if not placement or placement == (character["x"], character["y"], character["z"]):
        return character
    return dict(character, x=placement[0], y=placement[1], z=placement[2])


def consume(session):
    """Return the trusted combat seed for a queued ambush, or None otherwise."""
    from wakfu_server import (
        dungeon_runtime,
        owned_story_auto_start,
        owned_story_controller as controller,
    )

    state, store = session.state, session.runtime.STORE
    ticket = getattr(state, "owned_story_ambush_admission", None)
    state.owned_story_ambush_admission = None
    character = state.character
    if (
        isinstance(ticket, dict)
        and ticket.get("schema") == SCHEMA
        and ticket.get("account_id") == state.account_id
        and ticket.get("generation") == state.generation
        and ticket.get("owner") == character["id"]
    ):
        # Movement may invalidate a genuine one-use ticket before admission.
        # Its next idle poll must observe readiness again, even after rejection.
        state.connection.owned_story_auto_frontier = None
    if not character.get("instance_id"):
        return None
    with store.connection() as db:
        if not controller.recognizes_instance(db, character["instance_id"]):
            return None
        _, configuration = dungeon_runtime.configuration_for_instance(
            db, character["instance_id"]
        )
        selected = controller.policy(configuration)
        if selected is None or owned_story_auto_start.declaration(selected) is None:
            return None
        group = state.selected_group
        row = db.execute(
            "SELECT r.group_id,r.asset_map_id,r.room_order,g.members,g.status "
            "FROM dungeon_room_spawn_receipts r JOIN combat_groups g "
            "ON g.map_id=r.asset_map_id AND g.instance_id=r.instance_id AND g.group_id=r.group_id "
            "WHERE r.instance_id=%s AND r.group_id=%s",
            (character["instance_id"], group["key"][2]),
        ).fetchone()
        if row is None:
            return None
        policy = owned_story_auto_start.requirements(selected, row["room_order"])
        if policy is None:
            return None
        selected, completed = controller._scope(db, store, character)
        expected_pose = {
            key: character[key] for key in ("map_id", "instance_id", "x", "y", "z")
        }
        if (
            not isinstance(ticket, dict)
            or ticket.get("schema") != SCHEMA
            or ticket.get("account_id") != state.account_id
            or ticket.get("generation") != state.generation
            or ticket.get("owner") != character["id"]
            or ticket.get("profile_sha256") != controller._digest(selected)
            or ticket.get("pose") != expected_pose
            or ticket.get("attack_body") != state.body
            or ticket.get("room_order") != row["room_order"]
            or ticket.get("group_id") != row["group_id"]
            or ticket.get("ready_steps") != tuple(policy["requires"])
            or not owned_story_auto_start.room_ready(selected, policy, completed)
            or row["status"] != "available"
            or row["asset_map_id"] != selected["map_id"]
            or tuple(group["key"])
            != (selected["map_id"], character["instance_id"], row["group_id"])
            or tuple(row["members"]) != tuple(group["members"])
            or not row["members"]
        ):
            raise ValueError(
                "Owned ambush requires its issued native group and ready pose"
            )
        rooms = [
            room
            for room in configuration["topology"]["rooms"]
            if room["order"] == row["room_order"]
        ]
        pose = tuple(character[key] for key in ("x", "y", "z"))
        if len(rooms) != 1 or pose not in set(map(tuple, rooms[0]["cells"])):
            raise ValueError(
                "Owned ambush starting pose left its native encounter room"
            )
        return _placement(selected, rooms[0], configuration, pose)
