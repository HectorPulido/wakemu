"""Settle distinct Zinit milestones from the authenticated Ogrest raid result."""

from copy import deepcopy

from wakfu_server.combat_boss_score_policy import OGREST_SCORE, native_score_policy

from . import storage
from .mission_progress import ObjectivePrerequisiteUnavailable
from .owned_quest_encounters import _advance

QUEST_ID = 3873
OBJECTIVE_ID = 8193
PROFILE_ID = "zinit-ogrest-final-confrontation"
MINIMUM_TEAM_SCORE = 1_500_000
APPRENTICE_PROFILE_ID = "zinit-ogrest-apprentice-and-wrath"
APPRENTICE_ACHIEVEMENT_ID = 3788
APPRENTICE_OBJECTIVE_ID = 7800
APPRENTICE_VARIABLE_ID = "671"
APPRENTICE_MINIMUM_TEAM_SCORE = 1_000_000
APPRENTICE_DEFINITION_SHA256 = (
    "12588e2a11c6b6392a5b60ee52883d52b784514c42625f9af1e293ee4f227e22"
)


def _qualified_exit(db, character, fight, profile_id):
    """Read the same living participant and genuine final-cell authority."""
    profile = getattr(fight, "boss_score_profile", None)
    if (
        profile is None
        or profile.get("encounter_controller") != OGREST_SCORE.name
        or fight.phase != "finished"
        or native_score_policy(profile) != OGREST_SCORE
        or fight.winner != profile["player_team"]
    ):
        return None
    identity, owner = character["id"], character["account_id"]
    actor = fight.actors.get(identity)
    if (
        identity not in profile["player_ids"]
        or actor is None
        or actor.owner_id != owner
        or actor.controlled is not True
        or actor.team != fight.winner
        or getattr(actor, "pve_withdrawn", False)
        or not fight._in_play(actor)
    ):
        return None
    row = db.execute(
        "SELECT r.score,r.snapshot,e.snapshot AS profile "
        "FROM boss_score_terminal_receipts r JOIN boss_score_encounters e USING(fight_id) "
        "JOIN combat_fights f ON f.id=r.fight_id "
        "JOIN combat_fight_participants p ON p.fight_id=r.fight_id "
        "JOIN dungeon_room_encounters d ON d.fight_id=f.id AND d.player_team=p.team "
        "JOIN dungeon_instances i ON i.instance_id=d.instance_id "
        "WHERE r.fight_id=%s AND f.status='finished' AND f.fight_kind='pve' "
        "AND p.character_id=%s AND p.account_id=%s AND p.team=%s "
        "AND d.encounter_scope='main' AND i.start_map_id=1156 "
        "AND i.definition_id=131 AND i.context_route_key='native_dungeon_131' "
        "AND NOT EXISTS (SELECT 1 FROM combat_pve_withdrawals w "
        "WHERE w.fight_id=p.fight_id AND w.character_id=p.character_id) "
        "AND EXISTS (SELECT 1 FROM mission_toolkit_active WHERE profile_id=%s)",
        (fight.id, identity, owner, actor.team, profile_id),
    ).fetchone()
    if row is None or row["profile"] != profile:
        return None
    terminal, score = row["snapshot"], row["score"]
    exit_receipt = terminal.get("native_terminal_authority")
    if (
        not isinstance(exit_receipt, dict)
        or terminal.get("encounter_controller") != OGREST_SCORE.name
        or terminal.get("score") != score
        or terminal.get("survived") is not True
        or terminal.get("winning_team") != fight.winner
        or type(score) is not int
        or exit_receipt.get("policy") != OGREST_SCORE.name
        or exit_receipt.get("result") != "victory"
        or exit_receipt.get("source") != "actual_owned_player_turn_end"
        or exit_receipt.get("area_reference") != 1255
        or exit_receipt.get("score") != score
    ):
        return None
    return score, exit_receipt


def settle(db, store, character, fight):
    """Award the raid's team score only to each eligible surviving owner."""
    result = _qualified_exit(db, character, fight, PROFILE_ID)
    if result is None or result[0] < MINIMUM_TEAM_SCORE:
        return None
    score, exit_receipt = result
    identity = character["id"]
    state = storage.load_locked(db, identity)
    if QUEST_ID not in state["running"] or OBJECTIVE_ID in state["objectives"]:
        return None
    key = f"ogrest-final-confrontation:{fight.id}"
    try:
        packets = _advance(
            db,
            store,
            character,
            {"quest_id": QUEST_ID},
            OBJECTIVE_ID,
            key,
            {"fight_id": fight.id, "team_score": score, "exit": exit_receipt},
        )
    except ObjectivePrerequisiteUnavailable:
        return None
    storage.enqueue_notifications(
        db,
        identity,
        key,
        [{"opcode": opcode, "payload_hex": body.hex()} for opcode, body in packets],
    )
    return {"packets": packets, "notification_key": key}


def _plan_apprentice(before, definition, now_ms):
    from .conversation import _digest

    if _digest(definition) != APPRENTICE_DEFINITION_SHA256:
        raise ValueError("Ogrest apprentice achievement differs from its native source")
    state = deepcopy(before)
    value = state["variables"].get(APPRENTICE_VARIABLE_ID, 0) + 1
    if value >= 2**63:
        raise ValueError("Ogrest victory counter overflow")
    state["variables"][APPRENTICE_VARIABLE_ID] = value
    identity, objective = APPRENTICE_ACHIEVEMENT_ID, APPRENTICE_OBJECTIVE_ID
    if identity in state["completed"]:
        return state, [], [], []
    objectives = [] if objective in state["objectives"] else [objective]
    state["objectives"] = sorted(set(state["objectives"]) | {objective})
    state["completed"] = sorted(set(state["completed"]) | {identity})
    state["running"] = [value for value in state["running"] if value != identity]
    state["tracking"] = [value for value in state["tracking"] if value != identity]
    state["completion_dates"][str(identity)] = now_ms
    state["recent"] = (state["recent"] + [{"id": identity, "date_ms": now_ms}])[-255:]
    return (
        state,
        [(identity, reward) for reward in definition["cjK"]],
        objectives,
        [identity],
    )


def settle_apprentice(db, store, character, fight):
    """Record a native 671 unit from one authenticated surviving exit."""
    result = _qualified_exit(db, character, fight, APPRENTICE_PROFILE_ID)
    if result is None or result[0] < APPRENTICE_MINIMUM_TEAM_SCORE:
        return None
    from . import mission_dependencies

    score, exit_receipt = result
    identity = character["id"]
    row = db.execute(
        "SELECT data FROM native_quest_metadata_definitions WHERE revision="
        "(SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1) "
        "AND definition_id=%s",
        (APPRENTICE_ACHIEVEMENT_ID,),
    ).fetchone()
    if row is None:
        raise ValueError("Missing installed Ogrest apprentice achievement")
    definition = row["data"]["native"]
    before = storage.load_locked(db, identity)
    now_ms = int(store.now().timestamp() * 1000)
    planned = _plan_apprentice(before, definition, now_ms)
    key = f"ogrest-apprentice-success:{fight.id}"
    if not storage.record_event(
        db,
        identity,
        key,
        {
            "fight_id": fight.id,
            "team_score": score,
            "exit": exit_receipt,
            "achievement_id": APPRENTICE_ACHIEVEMENT_ID,
            "objective_id": APPRENTICE_OBJECTIVE_ID,
            "variable_id": int(APPRENTICE_VARIABLE_ID),
        },
    ):
        return None
    settled = mission_dependencies.settle(
        db,
        store,
        character,
        before,
        planned,
        {APPRENTICE_ACHIEVEMENT_ID: definition},
        (),
        now_ms=now_ms,
    )
    packets = settled["packets"]
    storage.enqueue_notifications(
        db,
        identity,
        key,
        [{"opcode": opcode, "payload_hex": body.hex()} for opcode, body in packets],
    )
    return {"packets": packets, "notification_key": key}
