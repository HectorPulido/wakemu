"""Finish a Percedal lesson from its committed admission and native victory."""

from . import lifecycle, percedal_training as training, service, storage, wire


def settle(db, store, character, fight, participants):
    """Reserve this cycle's rewards and journal in the caller's savepoint."""
    record = getattr(fight, "percedal_training_admission", None)
    summon = getattr(fight, "percedal_opening_summon", None)
    if record is None or summon is None:
        return None
    admission = training.Admission.from_record(record)
    identity, owner = character["id"], character["account_id"]
    if (identity, owner) != (
        admission.whistle.character_id,
        admission.whistle.account_id,
    ):
        return None

    admission_key = f"percedal-training:fight:{fight.id}:admission"
    victory_key = f"fight:{fight.id}"
    receipts = {
        row["event_key"]: row["payload"]
        for row in db.execute(
            "SELECT event_key,payload FROM character_achievement_events "
            "WHERE character_id=%s AND event_key=ANY(%s)",
            (identity, [admission_key, victory_key]),
        ).fetchall()
    }
    if receipts.get(admission_key) != {
        "kind": "percedal_training_fight_admission",
        "admission": record,
    }:
        return None
    cycle = admission.whistle.cycle
    victory = receipts.get(victory_key)
    if victory is None:
        return None
    defeated = set(victory.get("original_breeds", ()))
    matching = [
        quest
        for quest in admission.qualified_quest_ids
        if training.ASSIGNMENTS[quest].breed in defeated
    ]
    if not matching:
        return None

    before = storage.load_locked(db, identity)
    active = set(before["running"])
    accepted = [
        row["definition_id"]
        for row in db.execute(
            "SELECT definition_id FROM character_recurring_mission_cycles "
            "WHERE character_id=%s AND definition_id=ANY(%s) AND cycle_index=%s "
            "AND completed_at_ms IS NULL ORDER BY definition_id FOR UPDATE",
            (identity, matching, cycle),
        ).fetchall()
        if row["definition_id"] in active
    ]
    if not accepted:
        return None
    definitions = lifecycle._native(db, accepted)
    if set(definitions) != set(accepted):
        raise ValueError("Missing installed Percedal training definition")

    now_ms = int(store.now().timestamp() * 1000)
    witness = training.OpeningSummon(**summon)
    party = tuple((row["character_id"], row["account_id"]) for row in participants)
    completed, objectives = [], []
    after = before
    for quest in accepted:
        candidate, rewards, changed = training.finish(
            admission,
            receipts[admission_key]["admission"],
            character,
            after,
            definitions[quest],
            fight=fight,
            event=victory,
            party=party,
            opening_summon=witness,
            now_ms=now_ms,
        )
        if not changed:
            continue
        objective = training.ASSIGNMENTS[quest].objective
        key = f"percedal-training:{quest}:{cycle}:complete"
        if not storage.record_event(
            db,
            identity,
            key,
            {
                "kind": "percedal_training_victory",
                "fight_id": fight.id,
                "quest_id": quest,
                "objective_id": objective,
                "cycle": cycle,
                "opening_summon": summon,
            },
        ):
            continue
        for reward in rewards:
            storage.claim_reward(
                db, identity, quest, f"cycle:{cycle}", reward["d"], reward
            )
        after = candidate
        completed.append(quest)
        objectives.append(objective)
    if not completed:
        return None

    storage.store(db, identity, after)
    db.execute(
        "UPDATE character_recurring_mission_cycles SET completed_at_ms=%s "
        "WHERE character_id=%s AND definition_id=ANY(%s) AND cycle_index=%s",
        (now_ms, identity, completed, cycle),
    )
    packets = wire.changes(identity, before, after, objectives, completed, now_ms)
    packets.extend(service.drain_rewards(db, store, character))
    key = (
        f"percedal-training:{completed[0]}:{cycle}:complete"
        if len(completed) == 1
        else f"percedal-training:fight:{fight.id}:complete"
    )
    storage.enqueue_notifications(
        db,
        identity,
        key,
        [{"opcode": opcode, "payload_hex": body.hex()} for opcode, body in packets],
    )
    return {"packets": packets, "notification_key": key}
