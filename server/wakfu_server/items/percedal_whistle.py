"""Bind an owned whistle use to the next matching public encounter."""

from wakfu_server import dungeon_criteria, percedal_training_dialogue as offer
from wakfu_server.achievements import percedal_training as training, storage

from .inventory_items import decode_use
from .simple_item_actions import _idle


def arm(store, account_id, generation, character_id, body, *, in_fight):
    request = decode_use(body)
    if request["position"] is not None:
        raise ValueError("Use the training whistle on yourself.")
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character_id, selected=True)
        character = store.character(account_id, character_id, db)
        now = store.now()
        _idle(db, character_id, now)
        if (
            not offer._enabled(db)
            or character["health_dead"]
            or character["hp"] <= 0
            or not dungeon_criteria.evaluate(
                store, offer.BETA_CRITERION, character=character
            )
        ):
            raise ValueError("Percedal training is unavailable.")
        return training.arm(
            character,
            storage.load_locked(db, character_id),
            offer._definitions(db, training.LOW_TIER)[4024],
            offer._prior_cycles(db, character_id, offer._scope(db)),
            generation=generation,
            item_uid=request["uid"],
            now_ms=int(now.timestamp() * 1000),
            beta_mode=False,
            in_fight=in_fight,
        )


def bind(db, store, whistle, generation, fight_id, group_key, fight_model, monsters):
    map_id, instance_id, group_id = group_key
    if (
        map_id not in training.MAPS
        or instance_id != 0
        or fight_model != training.FIGHT_MODEL
        or not offer._enabled(db)
    ):
        return None
    character_id = whistle.character_id
    character = store.character(whistle.account_id, character_id, db)
    if character["map_id"] != map_id or not dungeon_criteria.evaluate(
        store, offer.BETA_CRITERION, character=character
    ):
        return None
    admission = training.admit(
        whistle,
        character,
        storage.load_locked(db, character_id),
        offer._prior_cycles(db, character_id, offer._scope(db)),
        generation=generation,
        group_id=group_id,
        fight_model=fight_model,
        members=monsters,
        party=((character_id, whistle.account_id),),
        now_ms=int(store.now().timestamp() * 1000),
    )
    if admission is None:
        return None
    record = admission.record()
    if not storage.record_event(
        db,
        character_id,
        f"percedal-training:fight:{fight_id}:admission",
        {"kind": "percedal_training_fight_admission", "admission": record},
    ):
        raise ValueError("Percedal fight admission already exists.")
    return record
