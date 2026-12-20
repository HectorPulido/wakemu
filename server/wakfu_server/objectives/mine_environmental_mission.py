"""Bridge earned regional environmental successes to the mission journal."""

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
RIKTUS_PLAIN = 79001
_OBJECTIVES = {(MAP_ID, GALLERIES): MINE_OBJECTIVE, (1134, RIKTUS_PLAIN): 8818}
_DIDI_DEFINITION = "069d95b64b4bb3dc21a0afcf0f70bbe4932f533bdb73d53a82ac6040948de973"


def matches(event, location):
    scope = event["map_id"], event["region_id"]
    return (
        scope in _OBJECTIVES
        and event["world_instance_id"] == location["instance_id"] == 0
        and scope == (location["map_id"], location.get("region_id"))
    )


def _ready(db, character_id, state, region, earned_at):
    if region == RIKTUS_PLAIN:
        if not {4257, 4258} <= set(state["running"]) or 8787 not in state["objectives"]:
            return False
        # An unacknowledged result from before Didi's assignment cannot count.
        start = db.execute(
            """SELECT payload, floor(extract(epoch FROM created_at) * 1000)::bigint AS accepted
            FROM character_achievement_events WHERE character_id=%s AND event_key=%s""",
            (character_id, "native-quest-conversation-activation:4258"),
        ).fetchone()
        return (
            start is not None
            and start["accepted"] <= earned_at
            and start["payload"]
            == dict(
                kind="qualified_native_conversation_activation_v1",
                quest_id=4258,
                speaker_id=-2251799934994792,
                native_definition_sha256=_DIDI_DEFINITION,
            )
        )
    surface_completed = state["completion_dates"].get(str(SURFACE_CHAFERS))
    return (
        MINE_CHAFERS in state["running"]
        and PARENT in state["running"]
        and SURFACE_OBJECTIVE in state["objectives"]
        and SURFACE_CHAFERS in state["completed"]
        and type(surface_completed) is int
        and earned_at >= surface_completed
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
    map_id, region = event["map_id"], event["region_id"]
    objective = _OBJECTIVES[map_id, region]
    already_credited = objective in state["objectives"]
    if not already_credited and not _ready(db, character_id, state, region, earned_at):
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
        (event["instance_id"], account_id, character_id, earned_at, map_id, region),
    ).fetchone()
    if entitlement is None or not (entitlement["scheduled"] or already_credited):
        return []
    token = f"environmental-entitlement:{entitlement['entitlement_id']}"
    if already_credited:
        # The send may fail after the journal transaction commits. Rebuild the
        # absolute objective update only for the same unacknowledged success.
        receipt = f"mission-toolkit:{EVENT_KIND}:{region}:{sha256(token.encode()).hexdigest()}"
        previous = db.execute(
            "SELECT payload FROM character_achievement_events "
            "WHERE character_id=%s AND event_key=%s",
            (character_id, receipt),
        ).fetchone()
        if previous is None or previous["payload"] != dict(
            kind=EVENT_KIND, reference=region, map_id=map_id, quantity=1
        ):
            return []
        return wire.changes(character_id, state, state, [objective], [], earned_at)
    character = store.character(account_id, character_id, db)
    if character is None or (character["map_id"], character["instance_id"]) != (
        map_id,
        0,
    ):
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token,
        EVENT_KIND,
        region,
    )
