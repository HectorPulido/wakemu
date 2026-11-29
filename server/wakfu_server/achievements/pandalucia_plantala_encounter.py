"""Original personal Plantala encounter with ordinary combat evidence."""

from wakfu_server import pandalucia_plantala_trap as trap

from . import source_quest_encounters as source


BINDING = "pandalucia-4664-plantala-lure"
OBJECTIVES = (9611, 9612, 9613)
APPROACH = [2, -58, -80]
ROSTER = [{"reference": 5035, "count": 1}, {"reference": 5036, "count": 1}]


def validate_binding(row):
    entry, action, group = row["source"], row["action"], row["group"]
    trap.validate_rule(
        dict(
            descriptor_id=entry["descriptor_id"],
            wire_action=action["wire_action"],
            action_criterion=action["criterion"],
            group_cog=group["cog"],
            group_cod=group["cod"],
            group_coe=group["coe"],
            group_cof=group["cof"],
            effects=[
                dict(effect, effect_reference=effect["action_reference"])
                for effect in action["effects"]
            ],
        )
    )
    if (
        not trap.is_source(entry["map_id"], entry["id"])
        or (entry["x"], entry["y"], entry["z"]) != (3, -58, -80)
        or entry["type"] != "GenericActivableInteractiveElement"
        or row["approaches"] != [APPROACH]
        or row["native_occupation_ms"] != trap.DURATION_MS
        or row["quest_id"] != 4664
        or row["objective_id"] != OBJECTIVES[0]
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["roster"] != ROSTER
    ):
        raise ValueError("Plantala lure differs from its reviewed personal source")


def lure_ready(state, *, is_hero):
    # One interaction places the trap when both callbacks are otherwise eligible.
    return not source.source_guard(
        trap.PLACEMENT_CRITERION, state, is_hero=is_hero
    ) and source.source_guard(trap.LURE_CRITERION, state, is_hero=is_hero)


def owns_group(db, character, members, key):
    """Check the exact source for privacy on map 1252, after generic ownership."""
    if tuple(key[:2]) != (trap.MAP_ID, 0) or character["map_id"] != trap.MAP_ID:
        return False
    saved = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character["id"], f"quest-source-actor:{-members[0]['id']}"),
    ).fetchone()
    if saved is None or saved["payload"].get("binding") != BINDING:
        return False
    payload = saved["payload"]
    if (
        payload.get("schema") != source.SCHEMA
        or payload.get("owner") != character["id"]
        or payload.get("group_key") != list(key)
        or payload.get("members") != list(members)
    ):
        raise ValueError("Plantala encounter ownership receipt changed")
    return True


def retained_group(db, character, row):
    """Use the previous group after a loss; a win with missing goals can retry."""
    key_prefix = source._spawn_key(row) + ":"
    previous = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key LIKE %s "
        "ORDER BY created_at DESC, event_key DESC LIMIT 1",
        (character["id"], key_prefix + "%"),
    ).fetchone()
    if previous is None:
        return None
    receipt = previous["payload"]
    if (
        receipt.get("schema") != source.SCHEMA
        or receipt.get("owner") != character["id"]
        or receipt.get("binding") != BINDING
        or receipt.get("source_sha256") != source._source_digest(row)
        or receipt.get("group_key", [])[:2] != [trap.MAP_ID, 0]
    ):
        raise ValueError("Plantala lure lost its original owner or group")
    group = db.execute(
        "SELECT members,status FROM combat_groups WHERE map_id=%s "
        "AND instance_id=%s AND group_id=%s",
        tuple(receipt["group_key"]),
    ).fetchone()
    if group is None or group["status"] == "defeated":
        return None
    if group["members"] != receipt["members"] or group["status"] != "available":
        raise ValueError("Plantala lure expected an available original group")
    return receipt


def damage_objectives(events, owner, opponents):
    """Offer the checklist outcomes only for server-recorded positive damage."""
    observations = {}
    for event in events:
        if (
            event.get("kind") != "damage"
            or type(event.get("amount")) is not int
            or event["amount"] <= 0
        ):
            continue
        attacker, target = event.get("source_id"), event.get("target_id")
        if attacker == owner and target in opponents:
            observations.setdefault(9612, event)
        if attacker in opponents and target == owner:
            observations.setdefault(9613, event)
    return observations


def instructions():
    from wakfu_server.ecology_feedback import information

    return information(
        "Deal damage to a trapped creature and let one damage you. "
        "Win the fight to record any remaining objectives."
    )


def settle_objectives(db, store, character, row, fight, original, payload):
    witnesses = damage_objectives(fight.events, character["id"], original)
    evidence = dict(
        schema=source.SCHEMA,
        kind="genuine_plantala_lure_victory",
        fight_id=fight.id,
        group_key=payload["group_key"],
        source_object=trap.OBJECT_ID,
        owner=character["id"],
    )
    packets = []
    for objective in OBJECTIVES:
        if objective != OBJECTIVES[0] and objective not in witnesses:
            continue
        proof = dict(evidence)
        if objective in witnesses:
            event = witnesses[objective]
            proof.update(
                kind="plantala_lure_damage",
                damage={
                    field: event.get(field)
                    for field in ("source_id", "target_id", "amount", "sequence")
                },
            )
        packets.extend(
            source._advance(
                db,
                store,
                character,
                dict(row, objective_id=objective),
                event_key=f"plantala-lure-objective:{objective}",
                evidence=proof,
            )
        )
    return packets
