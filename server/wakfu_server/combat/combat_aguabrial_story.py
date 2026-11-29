"""Durable earned story7835 progression, independent of combat-win rewards.

This explicit reconstruction consumes the actual native duel's KO receipt.
It commits the qualified combat witness. The owned Well's scene continuation
uses that witness and settles the quest through the normal journal transaction.
"""
from .combat_aguabrial_scene import POLICY, earned_story_continuation, story_admission
from .combat_quest_scene_authority import authenticated_quest_fact


def settle_aguabrial_story(store, db, fight, members):
    """Record the combat-only witness inside the ordinary settlement transaction."""
    admission = story_admission(fight)
    if admission is None:
        return {}
    if fight.phase != "finished" or fight.winner not in (0, 1):
        raise ValueError("Story continuation requires actual resolved combat")
    receipt = earned_story_continuation(fight)
    if receipt is None:
        return {}
    identity, owner = receipt["participant_id"], receipt["account_id"]
    matching = [
        row
        for row in members
        if row["character_id"] == identity and row["account_id"] == owner
    ]
    if len(matching) != 1 or not matching[0].get("session_generation"):
        raise ValueError("Story continuation lacks actual fenced participant")
    member = matching[0]
    actor = fight.actors[identity]
    if actor.team == fight.winner or member.get("withdrawn", False):
        return {}
    participant = db.execute(
        "SELECT p.team,f.status,f.fight_kind FROM combat_fight_participants p "
        "JOIN combat_fights f ON f.id=p.fight_id WHERE p.fight_id=%s "
        "AND p.character_id=%s AND p.account_id=%s",
        (fight.id, identity, owner),
    ).fetchone()
    if (
        participant is None
        or participant["status"] != "finished"
        or participant["fight_kind"] != "pve"
        or participant["team"] != actor.team
    ):
        raise ValueError("Story continuation lacks durable ordinary fight participant")
    # Re-fence the live session and current original quest before any progress.
    # A changed unrelated objective does not invalidate this earned scene.
    fact = authenticated_quest_fact(
        store,
        db,
        account_id=owner,
        generation=member["session_generation"],
        character_id=identity,
        quest_id=3797,
        objective_id=7835,
        required_completed_objectives=(7834,),
    )
    if fact is None:
        return {}

    from wakfu_server.achievements import storage

    key = f"aguabrial-story:{fight.id}:{identity}"
    event = dict(receipt, kind=POLICY, quest_id=3797, objective_id=7835)
    storage.record_event(db, identity, key, event)
    return {}
