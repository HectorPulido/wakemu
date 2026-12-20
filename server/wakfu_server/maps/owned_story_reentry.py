"""Resume an earned paid solo story run without resetting its native mechanics.

This is called only inside the existing owned-transfer transaction, after its
source departure and before normal target admission. The original instance,
pinned policy, room progress and controller receipts remain unchanged. Normal
`reused=True` admission retains its existing once-per-run native payment rule.
"""

from copy import deepcopy

from wakfu_server import dungeon_instances, dungeon_runtime_config, player_parties
from wakfu_server import owned_story_controller, owned_companion_rescue
from wakfu_server.achievements import storage


def paid_narrative(configuration):
    """Only the already declared roomless narrative context is persistent."""
    from wakfu_server.owned_noncombat_context import NARRATIVE

    return (
        configuration.get("topology", {}).get("policy") == NARRATIVE
        and configuration["topology"].get("rooms") == []
        and configuration.get("compiled_plan", {}).get("rooms") == []
    )


def _eligible(configuration, selected, state):
    if paid_narrative(configuration):
        return selected["admission"]["quest_id"] in set(state["running"]) | set(
            state["completed"]
        )
    if _finite_sample_run(selected):
        return selected["admission"]["quest_id"] in state["running"]
    return owned_companion_rescue.can_reenter(selected, state)


def _finite_sample_run(selected):
    from wakfu_server import owned_story_resource_slots, quest_resource_slots

    if selected.get("native_sources") is None:
        return False
    template = owned_story_resource_slots._template(selected)
    return (
        template is not None
        and template["replenishment"] == quest_resource_slots.FINITE_SAMPLES
    )


def compatible(previous, current):
    """An optional attachment cannot change already earned encounter mechanics."""
    old = owned_story_controller.policy(previous)
    new = owned_story_controller.policy(current)
    if old is None or new is None:
        return False
    old, new = deepcopy(old), deepcopy(new)
    old.pop("optional_companion", None)
    new.pop("optional_companion", None)
    if (
        old != new
        or previous["compiled_plan"]["rooms"] != current["compiled_plan"]["rooms"]
    ):
        return False
    if previous["topology"]["rooms"] != current["topology"]["rooms"]:
        return False
    for field in ("client_sha256", "topology_sha256"):
        if (
            previous["topology"]["exploration_geometry"][field]
            != current["topology"]["exploration_geometry"][field]
        ):
            return False
    return True


def _ready_receipts(db, character_id, route_key, run, policy, *, exact_entrance):
    visits = [
        step
        for step in policy["steps"]
        if step["kind"] == "world_ready"
        and step["reference"] == policy["map_id"]
        and not step["requires"]
    ]
    if not visits:
        return False
    for step in visits:
        visit = db.execute(
            "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (
                character_id,
                owned_story_controller._key(policy, run["instance_id"], step["id"]),
            ),
        ).fetchone()
        if visit is None or any(
            visit["payload"].get(key) != value
            for key, value in dict(
                schema=owned_story_controller.SCHEMA,
                profile_sha256=owned_story_controller._digest(policy),
                owner=character_id,
                instance_id=run["instance_id"],
                step=step["id"],
            ).items()
        ):
            return False
        if exact_entrance:
            evidence = visit["payload"].get("evidence")
            if not isinstance(evidence, dict) or any(
                evidence.get(key) != value
                for key, value in dict(
                    map_id=policy["map_id"],
                    instance_id=run["instance_id"],
                    route_key=route_key,
                    policy_version=run["context_policy_version"],
                    entry_map_id=run["entry_map_id"],
                    source_id=run["entry_object_id"],
                    destination_id=run["entry_destination_id"],
                ).items()
            ):
                return False
    return True


def paid_raft_continuation(db, session, resolved):
    """The once-awarded VIP ticket also covers retrying its unfinished challenge."""
    route = resolved["route"]
    native = resolved["native_destination"]
    members = session["members"]
    route_key = dungeon_instances.canonical_context_key(route)
    if (
        route_key != "quest-map-557-18981-1289"
        or (
            route.entry_map_id,
            route.entry_object_id,
            route.destination_id,
            route.start_map_id,
        )
        != (458, 18981, 1289, 557)
        or (native.get("item_reference"), native.get("cyW")) != (16833, 1)
        or len(members) != 1
    ):
        return False

    character_id = members[0]
    state = storage.load_locked(db, character_id)
    completed = set(state["completed"])
    running = set(state["running"])
    if 1262 not in completed or 1263 not in (completed | running) or 1264 in completed:
        return False
    # The native charge and entry transition commit in the same transaction.
    # Only an acknowledged entry to a returned solo visit can witness payment.
    visit = db.execute(
        "SELECT i.instance_id,i.context_policy_version,i.entry_map_id,"
        "i.entry_object_id,i.entry_destination_id "
        "FROM dungeon_instances i JOIN dungeon_instance_members m USING(instance_id) "
        "JOIN player_parties p ON p.id=i.party_id "
        "JOIN dungeon_transition_outbox e ON e.instance_id=i.instance_id "
        "AND e.character_id=m.character_id AND e.party_id=i.party_id "
        "WHERE m.character_id=%s AND i.created_by_character_id=m.character_id "
        "AND m.status='returned' AND i.status IN ('closed','completed') AND p.dungeon_solo "
        "AND i.context_route_key=%s "
        "AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id,i.start_map_id)"
        "=(458,18981,1289,557) "
        "AND (i.template_id,i.definition_id)=(%s,%s) "
        "AND NOT EXISTS (SELECT 1 FROM dungeon_instance_members other "
        "WHERE other.instance_id=i.instance_id AND other.character_id<>m.character_id) "
        "AND e.status='acknowledged' AND e.transition_kind='enter' "
        "AND (e.source_map_id,e.source_instance_id,e.destination_map_id,e.destination_instance_id)"
        "=(458,0,557,i.instance_id) "
        "AND (e.destination_x,e.destination_y,e.destination_z)=(%s,%s,%s) "
        "AND EXISTS (SELECT 1 FROM character_achievement_events a "
        "WHERE a.character_id=m.character_id AND "
        "a.event_key='owned-story:bilbyza-raft-557:' || i.instance_id || ':raft-loaded') "
        "ORDER BY i.instance_id LIMIT 1",
        (
            character_id,
            route_key,
            route.template_id,
            route.definition_id,
            *(resolved["destination"][coordinate] for coordinate in ("x", "y", "z")),
        ),
    ).fetchone()
    if visit is None:
        return False
    previous = dungeon_runtime_config.pinned_configuration(
        db, route_key, visit["context_policy_version"]
    )
    policy = owned_story_controller.policy(previous)
    return (
        policy is not None
        and policy["id"] == "bilbyza-raft-557"
        and policy["admission"]["quest_id"] == 1263
        and _ready_receipts(
            db, character_id, route_key, visit, policy, exact_entrance=True
        )
    )


def paid_sanctuary_continuation(db, session, resolved):
    """A returned character may resume the exact paid sanctuary before victory."""
    route = resolved["route"]
    native = resolved["native_destination"]
    members = session["members"]
    destination = resolved["destination"]
    route_key = dungeon_instances.canonical_context_key(route)
    if (
        route_key != "quest-map-807-21981-1572"
        or (
            route.entry_map_id,
            route.entry_object_id,
            route.destination_id,
            route.start_map_id,
        )
        != (805, 21981, 1572, 807)
        or tuple(destination.get(axis) for axis in ("map_id", "x", "y", "z"))
        != (807, 0, 52, -12)
        or (native.get("item_reference"), native.get("cyW")) != (18301, 1)
        or len(members) != 1
    ):
        return False

    owner = members[0]
    state = storage.load_locked(db, owner)
    completed, running = set(state["completed"]), set(state["running"])
    if 1766 not in completed or 1848 in completed or not ({1772, 1848} & running):
        return False
    visit = db.execute(
        "SELECT i.instance_id,i.context_policy_version,i.entry_map_id,"
        "i.entry_object_id,i.entry_destination_id "
        "FROM dungeon_instances i JOIN dungeon_instance_members m USING(instance_id) "
        "JOIN player_parties p ON p.id=i.party_id "
        "JOIN dungeon_transition_outbox e ON e.instance_id=i.instance_id "
        "AND e.character_id=m.character_id AND e.party_id=i.party_id "
        "JOIN dungeon_instances origin ON origin.instance_id=e.source_instance_id "
        "JOIN dungeon_instance_members origin_member ON origin_member.instance_id=origin.instance_id "
        "AND origin_member.character_id=m.character_id AND origin_member.status='returned' "
        "WHERE m.character_id=%s AND i.created_by_character_id=m.character_id "
        "AND origin.created_by_character_id=m.character_id "
        "AND origin.context_route_key='quest-generic-805-22165-618' "
        "AND origin.start_map_id=805 AND origin.status IN ('closed','completed') "
        "AND m.status='returned' AND i.status IN ('closed','completed') AND p.dungeon_solo "
        "AND i.context_route_key=%s "
        "AND (i.entry_map_id,i.entry_object_id,i.entry_destination_id,i.start_map_id)=(805,21981,1572,807) "
        "AND (i.template_id,i.definition_id)=(%s,%s) "
        "AND NOT EXISTS (SELECT 1 FROM dungeon_instance_members other "
        "WHERE other.instance_id=i.instance_id AND other.character_id<>m.character_id) "
        "AND e.status='acknowledged' AND e.transition_kind='enter' "
        "AND (e.source_map_id,e.destination_map_id,e.destination_instance_id)=(805,807,i.instance_id) "
        "AND (e.destination_x,e.destination_y,e.destination_z)=(0,52,-12) "
        "ORDER BY i.instance_id LIMIT 1",
        (owner, route_key, route.template_id, route.definition_id),
    ).fetchone()
    if visit is None:
        return False
    previous = dungeon_runtime_config.pinned_configuration(
        db, route_key, visit["context_policy_version"]
    )
    policy = owned_story_controller.policy(previous)
    return (
        policy is not None
        and policy["id"] == "ohwymi-sanctuary-807"
        and policy["admission"]["quest_id"] == 1772
        and _ready_receipts(db, owner, route_key, visit, policy, exact_entrance=True)
    )


def can_project_paid_return(db, character_id, resolved):
    """Read-only menu eligibility. Actual use repeats the checks under lock."""
    route = resolved["route"]
    route_key = dungeon_instances.canonical_context_key(route)
    owner = db.execute(
        "SELECT a.snapshot, q.policy_version FROM character_achievement_authority a "
        "JOIN characters c ON c.id=a.character_id "
        "JOIN dungeon_runtime_active_configurations q ON q.route_key=%s "
        "WHERE c.id=%s AND c.map_id=%s AND c.instance_id=0 AND c.deleted_at IS NULL",
        (route_key, character_id, route.entry_map_id),
    ).fetchone()
    if owner is None:
        return False
    configuration = dungeon_runtime_config.pinned_configuration(
        db, route_key, owner["policy_version"]
    )
    if not paid_narrative(configuration):
        return False
    selected = owned_story_controller.policy(configuration)
    if selected is None:
        return False
    return (
        _returned_visit(
            db,
            character_id,
            resolved,
            configuration,
            selected,
            owner["snapshot"],
            finite_sample_run=False,
            lock=False,
        )
        is not None
    )


def prepare(db, store, account_id, generation, character_id, resolved, configuration):
    """Restore only a genuinely entered, completed and returned owner's run."""
    selected = owned_story_controller.policy(configuration)
    if selected is None:
        return None
    native = resolved["native_destination"]
    finite_sample_run = _finite_sample_run(selected)
    if (
        native.get("cyW", 0) <= 0 or native.get("item_reference", 0) <= 0
    ) and not finite_sample_run:
        return None
    player_parties._lock_members(db, [character_id])
    store.lock_character(db, account_id, generation, character_id)
    character = store.character(account_id, character_id, db)
    if (
        character["instance_id"] != 0
        or character["map_id"] != resolved["route"].entry_map_id
    ):
        raise ValueError("Paid story resumption lost its actual source position")
    state = storage.load_locked(db, character_id)
    visit = _returned_visit(
        db,
        character_id,
        resolved,
        configuration,
        selected,
        state,
        finite_sample_run=finite_sample_run,
        lock=True,
    )
    if visit is None:
        return None
    run, current_party = visit
    revision = run["live_party_revision"]
    if current_party is None:
        revision += 1
        db.execute(
            "UPDATE player_parties SET leader_id=%s,revision=%s WHERE id=%s",
            (character_id, revision, run["party_id"]),
        )
        db.execute(
            "INSERT INTO player_party_members(character_id,party_id) VALUES(%s,%s)",
            (character_id, run["party_id"]),
        )
    db.execute(
        "UPDATE dungeon_instances SET status='active',ended_at=NULL,party_revision=%s,revision=revision+1 WHERE instance_id=%s",
        (revision, run["instance_id"]),
    )
    db.execute(
        "UPDATE dungeon_instance_members SET session_generation=%s,party_revision=%s WHERE instance_id=%s AND character_id=%s",
        (generation, revision, run["instance_id"], character_id),
    )
    return run["instance_id"]


def _returned_visit(
    db,
    character_id,
    resolved,
    configuration,
    selected,
    state,
    *,
    finite_sample_run,
    lock,
):
    if not _eligible(configuration, selected, state):
        return None
    route_key = dungeon_instances.canonical_context_key(resolved["route"])
    current_party = db.execute(
        "SELECT party_id FROM player_party_members WHERE character_id=%s",
        (character_id,),
    ).fetchone()
    narrative = paid_narrative(configuration)
    room_join = "" if narrative else "JOIN dungeon_room_runs r USING(instance_id) "
    room_guard = (
        "AND NOT EXISTS (SELECT 1 FROM dungeon_room_runs r WHERE r.instance_id=i.instance_id) "
        if narrative
        else "AND r.status='completed' AND r.current_room=jsonb_array_length(r.rooms) "
    )
    run = db.execute(
        "SELECT i.*,p.leader_id,p.dungeon_solo,p.revision AS live_party_revision "
        "FROM dungeon_instances i "
        + room_join
        + "JOIN dungeon_instance_members m ON m.instance_id=i.instance_id AND m.character_id=%s "
        "JOIN player_parties p ON p.id=i.party_id "
        "WHERE i.created_by_character_id=%s AND i.context_route_key=%s "
        "AND i.status IN ('closed','completed') "
        + room_guard
        + "AND m.status='returned' ORDER BY i.instance_id DESC LIMIT 1"
        + (
            (" FOR UPDATE OF i,m,p" if narrative else " FOR UPDATE OF i,r,m,p")
            if lock
            else ""
        ),
        (character_id, character_id, route_key),
    ).fetchone()
    if run is None:
        return None
    previous = dungeon_runtime_config.pinned_configuration(
        db, route_key, run["context_policy_version"]
    )
    prior_policy = owned_story_controller.policy(previous)
    if (
        not compatible(previous, configuration)
        or not _eligible(previous, prior_policy, state)
        or any(
            run[old] != getattr(resolved["route"], new)
            for old, new in (
                ("template_id", "template_id"),
                ("definition_id", "definition_id"),
                ("entry_map_id", "entry_map_id"),
                ("entry_object_id", "entry_object_id"),
                ("entry_destination_id", "destination_id"),
                ("start_map_id", "start_map_id"),
            )
        )
    ):
        return None
    members = db.execute(
        "SELECT character_id,status FROM dungeon_instance_members WHERE instance_id=%s ORDER BY character_id"
        + (" FOR UPDATE" if lock else ""),
        (run["instance_id"],),
    ).fetchall()
    party_members = db.execute(
        "SELECT character_id FROM player_party_members WHERE party_id=%s ORDER BY character_id",
        (run["party_id"],),
    ).fetchall()
    if members != [dict(character_id=character_id, status="returned")]:
        return None
    if current_party is not None:
        if (
            current_party["party_id"] != run["party_id"]
            or party_members != [dict(character_id=character_id)]
            or run["leader_id"] != character_id
        ):
            return None
    elif (
        run["dungeon_solo"] is not True or party_members or run["leader_id"] is not None
    ):
        return None
    admission = prior_policy["admission"]
    admitted_on_world_ready = (narrative or finite_sample_run) and admission[
        "objective_id"
    ] is None
    # Roomless admission without an objective emits no objective-entry receipt;
    # its exact World-ready evidence and native transition witness qualify it.
    if not admitted_on_world_ready:
        entry = db.execute(
            "SELECT payload FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (
                character_id,
                f"owned-story-entry:{run['instance_id']}:{admission['quest_id']}",
            ),
        ).fetchone()
        # The original native admission and its entry-item debit committed in the
        # same `_enter` transaction. A map visit, completion flag or admin TP cannot
        # create this owner-bound entry receipt plus its actual route transition.
        if entry is None or any(
            entry["payload"].get(key) != value
            for key, value in dict(
                schema="owned-quest-instance-v1",
                quest_id=admission["quest_id"],
                objective_id=admission["objective_id"],
                instance_id=run["instance_id"],
                route_key=route_key,
            ).items()
        ):
            return None
    if (narrative or finite_sample_run) and not _ready_receipts(
        db,
        character_id,
        route_key,
        run,
        prior_policy,
        exact_entrance=admitted_on_world_ready,
    ):
        return None
    witness = db.execute(
        "SELECT 1 FROM dungeon_transition_outbox WHERE instance_id=%s AND character_id=%s "
        "AND transition_kind='enter' AND source_map_id=%s AND destination_map_id=%s "
        "AND destination_instance_id=%s LIMIT 1",
        (
            run["instance_id"],
            character_id,
            run["entry_map_id"],
            run["start_map_id"],
            run["instance_id"],
        ),
    ).fetchone()
    busy = db.execute(
        "SELECT 1 FROM combat_fights f JOIN combat_fight_participants p ON p.fight_id=f.id "
        "WHERE p.character_id=%s AND f.status IN ('active','placement') LIMIT 1",
        (character_id,),
    ).fetchone()
    if witness is None or busy is not None:
        return None
    return run, current_party
