"""Bridge an earned Brakmar Galleries environmental success to the mission journal."""

from hashlib import sha256

from wakfu_server.achievements import mission_toolkit, storage, wire

MAP_ID = 1210
GALLERIES = 84001
EVENT_KIND = "environmental_completed"
SURFACE_CHAFERS = 4696
MINE_CHAFERS = 4697
PARENT = 4288
SURFACE_OBJECTIVE = 9730
MINE_OBJECTIVE = 9741


def matches(event, location):
    return (event["map_id"], event["world_instance_id"], event["region_id"]) == (
        MAP_ID,
        0,
        GALLERIES,
    ) and (location["map_id"], location["instance_id"], location.get("region_id")) == (
        MAP_ID,
        0,
        GALLERIES,
    )


def settle(db, store, event, participant, delivery, *, location):
    """Consume the selected owner's unacknowledged, earned completion."""

    account_id = delivery["account_id"]
    character_id = delivery["character_id"]
    earned_at = participant["completed_at_ms"]
    if (
        delivery["kind"] != "completed"
        or delivery.get("acknowledged_at_ms") is not None
        or not matches(event, location)
        or (
            participant["instance_id"],
            participant["account_id"],
            participant["character_id"],
        )
        != (event["instance_id"], account_id, character_id)
        or delivery["instance_id"] != event["instance_id"]
        or participant["eligible"] is not True
        or type(earned_at) is not int
        or participant["joined_at_ms"] > earned_at
        or delivery["created_at_ms"] != earned_at
    ):
        return []
    state = storage.load_locked(db, character_id)
    surface_completed = state["completion_dates"].get(str(SURFACE_CHAFERS))
    already_credited = MINE_OBJECTIVE in state["objectives"]
    if not already_credited and (
        MINE_CHAFERS not in state["running"]
        or PARENT not in state["running"]
        or SURFACE_OBJECTIVE not in state["objectives"]
        or SURFACE_CHAFERS not in state["completed"]
        or type(surface_completed) is not int
        or earned_at < surface_completed
    ):
        return []
    entitlement = db.execute(
        """SELECT r.entitlement_id, EXISTS (
            SELECT 1 FROM environmental_regional_schedule_slots s
            JOIN environmental_regional_schedule_policies policy USING (policy_key,version)
            JOIN environmental_regional_schedule_candidates candidate USING (policy_key,version)
            WHERE s.event_instance_id=e.instance_id AND s.map_id=e.map_id
            AND s.world_instance_id=e.world_instance_id AND s.region_id=e.region_id
            AND policy.sealed AND policy.map_id=s.map_id AND policy.region_id=s.region_id
            AND candidate.ordinal=s.candidate_ordinal
            AND (candidate.profile_key,candidate.profile_version)=(e.profile_key,e.version)
        ) AS scheduled
        FROM environmental_reward_entitlements r
        JOIN environmental_event_instances e USING (instance_id)
        JOIN environmental_runtime_profiles p USING (profile_key,version)
        WHERE r.instance_id=%s AND r.account_id=%s AND r.character_id=%s
        AND r.earned_at_ms=%s AND e.map_id=%s AND e.world_instance_id=0
        AND e.region_id=%s AND p.map_id=e.map_id AND p.region_id=e.region_id
        AND p.sealed""",
        (event["instance_id"], account_id, character_id, earned_at, MAP_ID, GALLERIES),
    ).fetchone()
    if entitlement is None or not (entitlement["scheduled"] or already_credited):
        return []
    token = f"environmental-entitlement:{entitlement['entitlement_id']}"
    if already_credited:
        # The send may fail after the journal transaction commits. Rebuild the
        # absolute objective update only for the same unacknowledged success.
        receipt = f"mission-toolkit:{EVENT_KIND}:{GALLERIES}:{sha256(token.encode()).hexdigest()}"
        previous = db.execute(
            "SELECT payload FROM character_achievement_events "
            "WHERE character_id=%s AND event_key=%s",
            (character_id, receipt),
        ).fetchone()
        if previous is None or previous["payload"] != dict(
            kind=EVENT_KIND, reference=GALLERIES, map_id=MAP_ID, quantity=1
        ):
            return []
        return wire.changes(character_id, state, state, [MINE_OBJECTIVE], [], earned_at)
    character = store.character(account_id, character_id, db)
    if character is None or (character["map_id"], character["instance_id"]) != (
        MAP_ID,
        0,
    ):
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token,
        EVENT_KIND,
        GALLERIES,
    )
