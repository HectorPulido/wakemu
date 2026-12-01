"""Reveal published stage-bound rewards only to their eligible owner."""

_STAGES = {
    325: {27553: 3277},
    525: {18098: 1187},
    535: {18287: 1244},
    554: {27669: 3229},
}

# Each private reward belongs to the literal entrance of its installed map.
# The same protected chest can only be shown to its current durable member.
_PRIVATE_VISITS = {
    3229: (554, 553, 19586, 1291),
    3277: (325, 323, 14294, 703),
}


def quest_for(map_id, object_id):
    return _STAGES.get(map_id, {}).get(object_id)


def active(db, character, quest_id):
    instance = character.get("instance_id", 0)
    visit = _PRIVATE_VISITS.get(quest_id)
    if visit is None:
        if instance != 0:
            return False
    elif (
        type(instance) is not int
        or instance <= 0
        or character["map_id"] != visit[0]
        or db.execute(
            "SELECT 1 FROM dungeon_instances i JOIN dungeon_instance_members m USING(instance_id) "
            "WHERE i.instance_id=%s AND m.character_id=%s AND m.status='active' "
            "AND i.status IN ('active','completed') "
            "AND (i.start_map_id,i.entry_map_id,i.entry_object_id,i.entry_destination_id)=(%s,%s,%s,%s)",
            (instance, character["id"], *visit),
        ).fetchone()
        is None
    ):
        return False
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_progress WHERE character_id=%s "
            "AND state->'running' @> jsonb_build_array(%s::integer) "
            "AND NOT (state->'completed' @> jsonb_build_array(%s::integer))",
            (character["id"], quest_id, quest_id),
        ).fetchone()
        is not None
    )


def project_snapshot_rows(store, character, rows):
    if character is None:
        return
    stages = _STAGES.get(character["map_id"], {})
    staged = [row for row in rows if row["id"] in stages]
    if not staged:
        return
    with store.connection() as db:
        for row in staged:
            source = db.execute(
                "SELECT l.state_payload_hex FROM native_generic_reward_locations l "
                "JOIN native_generic_reward_programs p USING(policy_id) "
                "WHERE l.map_id=%s AND l.object_id=%s AND p.sealed",
                (character["map_id"], row["id"]),
            ).fetchone()
            if (
                source is None
                or row["payload_hex"] != source["state_payload_hex"]
                or not active(db, character, stages[row["id"]])
            ):
                continue
            payload = bytes.fromhex(row["payload_hex"])
            if len(payload) != 19 or payload[:7] != bytes.fromhex("01020000000602"):
                raise ValueError("Invalid stage-bound native object state")
            # Change only bEI's existing visibility and usability bits.
            row["payload_hex"] = (payload[:9] + b"\x01\x01" + payload[11:]).hex()
