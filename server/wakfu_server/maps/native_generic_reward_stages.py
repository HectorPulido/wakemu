"""Reveal published stage-bound rewards only to their eligible owner."""

import struct

_STAGES = {
    325: {27553: 3277},
    525: {18098: 1187},
    535: {18287: 1244},
    554: {27669: 3229},
}

# The Temple's final box is a quest interaction, not an item reward program.
# Its own published action binds 2456 to objective 4862.
_HIDDEN_QUEST_BOXES = {926: {25008}}
_HIDDEN_BOX_STATE = "01020000000602000100000001010000000000"

# The Awake Dreggon's StoppingPositionTrigger covers all 28 tiles leading
# to 28490. Native bEd stops each WALKON while its state short equals one.
_NAP_TRIGGER = 28508
_AWAKE_TRIGGER_STATE = "01020000000602000101010000000000000000"

# Each private reward belongs to the literal entrance of its installed map.
# The same protected chest can only be shown to its current durable member.
_PRIVATE_VISITS = {
    3229: (554, 553, 19586, 1291),
    3277: (325, 323, 14294, 703),
}

_CHEST_ARTIFACTS = {3277: 21598, 3229: 21599}
_ARTIFACT_REPORTS = {
    (1118, -2251799934993220, 834): (
        3277,
        "Find the Rikiki Wand in the side room of the Sliptorium before reporting back.",
    ),
    (1119, -2251799934994305, 848): (
        3229,
        "Visit the show in Bilbyza and speak to the attendant to find the Luminescent Amulet.",
    ),
}


def private_artifact(character):
    """Return the travel grant that conflicts with this private quest chest."""
    if not character.get("instance_id"):
        return None
    for quest in _STAGES.get(character["map_id"], {}).values():
        if quest in _CHEST_ARTIFACTS:
            return quest, _CHEST_ARTIFACTS[quest]
    return None


def prepare_artifact_report(session, actor_id, action_id, packets):
    """Make the native dialogue test ownership before it displays a hand-in."""
    state = session.state
    character = state.character
    report = _ARTIFACT_REPORTS.get((character["map_id"], actor_id, action_id))
    if not report or character.get("instance_id"):
        return
    from wakfu_server.exploration_secrets import account_packet
    from wakfu_server.ecology_feedback import information

    quest, hint = report
    item = _CHEST_ARTIFACTS[quest]
    with session.runtime.STORE.connection() as db:
        if not _running(db, character["id"], quest):
            return
        if db.execute(
            "SELECT 1 FROM account_quest_items WHERE account_id=%s AND reference=%s AND quantity>0",
            (state.account_id, item),
        ).fetchone():
            return
        packet = account_packet(db, state.account_id, omit_projected=item)
    packets[:0] = [packet, information(hint)]
    # Restore the normal travel snapshot on the next world sync.
    state.artifact_inventory_visit = (character["id"], 0, (quest, item))


def sync_artifact_inventory(session):
    """Match the client's item checks to the current chest or paid entrance."""
    from wakfu_server.exploration_secrets import account_packet
    from wakfu_server.seasonal_transport import REUSABLE_ADMISSION_MAPS

    state = session.state
    character = state.character
    previous = getattr(state, "artifact_inventory_visit", None)
    chest = private_artifact(character)
    visit = (character["id"], character["instance_id"], chest) if chest else None
    admission_map = None
    if (
        not character.get("instance_id")
        and character["map_id"] in REUSABLE_ADMISSION_MAPS
    ):
        admission_map = character["map_id"]
        visit = (character["id"], 0, admission_map)
    if visit == previous:
        return
    # Only check membership on entry. A normal exit or an administrative
    # transfer must also restore travel access if the player skipped the chest.
    with session.runtime.STORE.connection() as db:
        omit = None
        if chest and active(db, character, chest[0]):
            omit = chest[1]
        packet = account_packet(
            db, state.account_id, omit_projected=omit, admission_map=admission_map
        )
    session.runtime.send(state.connection, state.service, *packet)
    state.artifact_inventory_visit = visit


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
    return _running(db, character["id"], quest_id)


def _running(db, character_id, quest_id):
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_progress WHERE character_id=%s "
            "AND state->'running' @> jsonb_build_array(%s::integer) "
            "AND NOT (state->'completed' @> jsonb_build_array(%s::integer))",
            (character_id, quest_id, quest_id),
        ).fetchone()
        is not None
    )


def _sleeping_trigger():
    from wakfu_server.dungeon_object_states import state_payload

    return state_payload(visible=False, usable=False, state_id=0)


def sleeping_dreggon_packet():
    payload = _sleeping_trigger()
    return 12344, struct.pack(">qH", _NAP_TRIGGER, len(payload)) + payload


def _project_nap_passage(store, character, rows):
    for row in rows:
        if row["id"] != _NAP_TRIGGER or row["payload_hex"] != _AWAKE_TRIGGER_STATE:
            continue
        with store.connection() as db:
            sleeping = db.execute(
                "SELECT 1 FROM character_achievement_progress WHERE character_id=%s "
                "AND (state->'completed' @> '[3692]'::jsonb OR "
                "(state->'running' @> '[3692]'::jsonb AND state->'objectives' @> '[7652]'::jsonb))",
                (character["id"],),
            ).fetchone()
        if sleeping is not None:
            row["payload_hex"] = _sleeping_trigger().hex()
        return


def project_snapshot_rows(store, character, rows):
    if character is None:
        return
    if character["map_id"] == 1146 and character.get("instance_id", 0) == 0:
        _project_nap_passage(store, character, rows)
    boxes = _HIDDEN_QUEST_BOXES.get(character["map_id"])
    if boxes and character.get("instance_id", 0) == 0:
        for row in rows:
            if row["id"] not in boxes or row["payload_hex"] != _HIDDEN_BOX_STATE:
                continue
            from wakfu_server.achievements import interactive_missions

            with store.connection() as db:
                action = struct.pack(">qHH", row["id"], 0, 0)
                if interactive_missions.running_binding(db, character, action):
                    _reveal(row)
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
            _reveal(row)


def _reveal(row):
    payload = bytes.fromhex(row["payload_hex"])
    if len(payload) != 19 or payload[:7] != bytes.fromhex("01020000000602"):
        raise ValueError("Invalid stage-bound native object state")
    # Change only bEI's existing visibility and usability bits.
    row["payload_hex"] = (payload[:9] + b"\x01\x01" + payload[11:]).hex()
