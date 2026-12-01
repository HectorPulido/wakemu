"""Klime's owner-validated journal and account recipe knowledge."""

import struct
from uuid import uuid4

PROFESSION_ID = 80
RECIPE_ID = 3206
QUEST_ID = 1216
PROFILE_ID = "frigost-klime-boots"
BOOK_ACTION = (16477, 3778, 245)


def valid_reward(reward):
    parameters = reward.get("ckl")
    return (
        (reward.get("native_class"), reward.get("d"), reward.get("ckk"))
        == ("aJP", 2082, False)
        and reward.get("ckk") is False
        and isinstance(parameters, (list, tuple))
        and all(type(value) is int for value in parameters)
        and tuple(parameters) == (PROFESSION_ID, RECIPE_ID)
    )


def learn(db, account_id):
    """Merge the native recipe without altering profession XP or counters."""
    from wakfu_server.profession_store import account_packet

    learned = db.execute(
        "INSERT INTO account_professions AS existing(account_id,profession_id,actions) "
        "VALUES(%s,%s,ARRAY[%s]::integer[]) "
        "ON CONFLICT(account_id,profession_id) DO UPDATE SET actions=ARRAY("
        "SELECT recipe FROM unnest(existing.actions || EXCLUDED.actions) AS recipe "
        "ORDER BY recipe) "
        "WHERE NOT %s = ANY(existing.actions) RETURNING profession_id",
        (account_id, PROFESSION_ID, RECIPE_ID, RECIPE_ID),
    ).fetchone()
    if learned is None:
        return []
    return [
        (13186, struct.pack(">ii", PROFESSION_ID, RECIPE_ID)),
        account_packet(db, account_id),
    ]


def read_journal(db, store, character):
    """Allow manual recipe discovery after accepting the native journal quest."""
    from wakfu_server.achievements import mission_toolkit, storage

    packets = mission_toolkit.settle(
        db,
        store,
        character,
        f"klime-journal:{uuid4().hex}",
        "item_action_completed",
        BOOK_ACTION[1],
        only_profile=PROFILE_ID,
    )
    if QUEST_ID in storage.load_locked(db, character["id"])["running"]:
        packets.extend(learn(db, character["account_id"]))
    return packets


def authorize(db, account_id, character, definition, recipe):
    """Keep the criterion-less secret recipe on its one native public station."""
    if (
        db is None
        or type(account_id) is not int
        or account_id <= 0
        or character is None
        or (character.get("map_id"), character.get("instance_id")) != (507, 0)
        or (
            definition.get("map_id"),
            definition.get("object_id"),
            definition.get("definition_id"),
            definition.get("profession_id"),
        )
        != (507, 18288, 137, PROFESSION_ID)
        or recipe.get("profession_id") != PROFESSION_ID
        or recipe.get("raw_clT") != ""
        or recipe.get("raw_cvc") != ""
        or recipe.get("raw_cvd") is not False
        or recipe.get("raw_ckE") != [0]
    ):
        raise ValueError("Klime's recipe requires its exact native public station")
    profession = db.execute(
        "SELECT actions FROM account_professions WHERE account_id=%s AND profession_id=%s",
        (account_id, PROFESSION_ID),
    ).fetchone()
    if profession is None or RECIPE_ID not in profession["actions"]:
        raise ValueError("Read Klime's journal before making his boots")
