"""Credit the Last Glimmer quest from the original Spirit scenario terminal."""

from wakfu_server.combat_encounter_objective import SceneTerminalEventReceipt
from wakfu_server.combat_encounter_objective_facts import objective_result_payload
from wakfu_server.combat_encounter_objective_spirit import (
    POLICY as SPIRIT_SCENE,
    spirit_admission,
)
from wakfu_server.combat_test_commands import winning_team_administrative_victory

from . import storage
from .mission_progress import ObjectivePrerequisiteUnavailable
from .owned_quest_encounters import _advance

QUEST = 5697
INVESTIGATED_CRASH = 11662
DEFEATED_SPIRIT = 11663
SPIRIT_POLICY = "wakemu-spirit-thirteen-rounds-v1"
SPIRIT_MAP = 1476


def settle(db, store, character, fight):
    """Require the authenticated scenario result already emitted for this owner."""
    record = getattr(fight, "native_encounter_objective_results", {}).get(SPIRIT_POLICY)
    if record is None or winning_team_administrative_victory(fight):
        return None
    identity, account = character["id"], character["account_id"]
    admission = spirit_admission(fight)
    if admission is None or admission["status"] not in ("granted", "cleaned"):
        return None
    source = admission["source"]
    if (
        source["map_id"] != SPIRIT_MAP
        or source["scenario_id"] != 2710
        or source["participant_id"] != identity
        or source["account_id"] != account
    ):
        return None
    state = storage.load_locked(db, identity)
    if (
        QUEST not in state["running"]
        or INVESTIGATED_CRASH not in state["objectives"]
        or DEFEATED_SPIRIT in state["objectives"]
    ):
        return None

    receipt = SceneTerminalEventReceipt.from_record(record)
    if (
        receipt.policy != SPIRIT_POLICY
        or receipt.fight_id != fight.id
        or receipt.map_id != SPIRIT_MAP
        or receipt.admission_digest != source["admission_digest"]
        or receipt.scene_contract_policy != SPIRIT_SCENE
        or receipt.boss_reference != 5848
        or receipt.boss_actor_id != source["original_actor_id"]
        or receipt.objective_key != "spirit-native-result"
        or receipt.terminal_kind != "native_boss_defeated"
        or receipt.terminal_root != 411013
        or receipt.source != "actual_completed_objective_round"
        or receipt.boundary != "completed_round"
        or receipt.table != 13
        or receipt.score < 200_000
    ):
        return None

    result_key = f"scenario-result:{fight.id}:{SPIRIT_POLICY}"
    objective_fact = db.execute(
        "SELECT payload FROM objectives_events "
        "WHERE account_id=%s AND character_id=%s AND event_key=%s",
        (account, identity, result_key),
    ).fetchone()
    if objective_fact is None or objective_fact["payload"] != objective_result_payload(
        receipt
    ):
        return None

    key = f"last-glimmer-spirit:{fight.id}"
    try:
        packets = _advance(
            db,
            store,
            character,
            {"quest_id": QUEST},
            DEFEATED_SPIRIT,
            key,
            {
                "fight_id": fight.id,
                "terminal": receipt.to_record(),
                "source_event": result_key,
            },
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
