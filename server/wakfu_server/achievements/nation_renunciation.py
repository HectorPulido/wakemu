"""Settle Bossowl's existing Migrant Song dialogue with the owned wallet."""

import struct
from copy import deepcopy

from wakfu_server import nation_state

from . import lifecycle, mission_progress, recurring_missions, storage, wire
from .conversation import _digest


QUEST = 1323
OBJECTIVE = 2440
ACTOR = -2251799934981709
ACTION = 149
DEFINITION_SHA256 = "9f43f8638fd34f39f7f30b6947e50edfee6769642e4a407718d7a0cf95f106c7"
CHOICES_SHA256 = "1664ace24d7584100c20c308e1c3ac8a3d992ae245b1900801e46f67bb33c9ff"
GRAPH = {
    (2437, 10309): 4128,
    (2437, 10314): 4129,
    (4128, 10310): 4129,
    (4128, 10311): 0,
    (4128, 10315): 0,
    (4129, 10312): 4130,
    (4129, 10313): 0,
    (4129, 10316): 0,
    (4130, 10317): 0,
}
ACCEPT = (4128, 10310)
RENOUNCE = (4129, 10312)
OWNED_CRITERIA = frozenset((10310, 10312, 10315, 10316))


def matches(row):
    return (
        row["actor_id"] == ACTOR
        and (row["map_id"], row["instance_id"], row["reference_id"]) == (527, 0, 1709)
        and row["action_ids"] == [ACTION]
        and row["dialogue_root"] == 2437
    )


def definition(db):
    native = lifecycle._native(db, {QUEST}).get(QUEST)
    if native is None:
        return None
    if _digest(native) != DEFINITION_SHA256:
        raise ValueError("The installed Migrant Song definition changed")
    return native


def add_graph(graph, nodes):
    installed = sorted(
        (node, choice["id"], choice["criteria"], choice["type"])
        for node in {node for node, _ in GRAPH}
        for choice in nodes[node]["choices"]
        if (node, choice["id"]) in GRAPH
    )
    if _digest(installed) != CHOICES_SHA256 or graph.keys() & GRAPH.keys():
        raise ValueError("The installed Migrant Song dialogue changed")
    graph.update(GRAPH)


def price(level):
    if type(level) is not int or level < 1:
        raise ValueError("Missing real level for citizenship renunciation")
    for maximum, cost in ((50, 5_000), (100, 25_000), (150, 50_000)):
        if level <= maximum:
            return cost
    return 100_000


def _can_reset(state, native, now_ms):
    if QUEST in state["running"]:
        return False
    if QUEST not in state["completed"]:
        return True
    completed = state.get("completion_dates", {}).get(str(QUEST))
    return completed is not None and now_ms >= completed + native["cjL"] * 1000


def authorize(db, store, character, native, choice_id):
    from wakfu_server.owned_story_npcs import _wallet_balance

    from .source_quest_encounters import _hero

    row = db.execute(
        "SELECT COALESCE(p.state, a.snapshot) AS state "
        "FROM character_achievement_authority a LEFT JOIN character_achievement_progress p "
        "ON p.character_id=a.character_id WHERE a.character_id=%s",
        (character["id"],),
    ).fetchone()
    if row is None:
        return False
    state = row["state"]
    if choice_id in (10310, 10315):
        reset_ready = _can_reset(state, native, int(store.now().timestamp() * 1000))
        if choice_id == 10315:
            return not reset_ready
        return (
            reset_ready
            and nation_state.nation_id(character) != 0
            and not _hero(db, character)
        )
    has_funds = _wallet_balance(db, character["account_id"]) >= price(
        character["level"]
    )
    if choice_id == 10316:
        return not has_funds
    return (
        has_funds
        and QUEST in state["running"]
        and nation_state.nation_id(character) != 0
        and not _hero(db, character)
    )


def accept(db, store, character, native):
    from .source_quest_encounters import _hero

    owner = character["id"]
    before = storage.load_locked(db, owner)
    now_ms = int(store.now().timestamp() * 1000)
    if (
        not _can_reset(before, native, now_ms)
        or nation_state.nation_id(character) == 0
        or _hero(db, character)
    ):
        raise ValueError("Migrant Song is unavailable")
    resetting = QUEST in before["completed"]
    baseline = recurring_missions.reset(before, native) if resetting else before
    after = deepcopy(baseline)
    after["running"] = sorted(set(after["running"]) | {QUEST})
    mission_progress.auto_track(after, QUEST)
    if not storage.record_event(
        db,
        owner,
        f"native-migrant-song:{now_ms}:accept",
        {"kind": "native_migrant_song_accept", "quest_id": QUEST},
    ):
        raise ValueError("Migrant Song acceptance already settled")
    storage.store(db, owner, after)
    packets = [(13205, struct.pack(">qi", owner, QUEST))] if resetting else []
    return packets + wire.changes(
        owner,
        baseline,
        after,
        [],
        [],
        now_ms,
        already_reset=(QUEST,) if resetting else (),
    )


def renounce(db, store, character):
    from wakfu_server.owned_story_npcs import _consume_wallet
    from .source_quest_encounters import _hero

    owner, account = character["id"], character["account_id"]
    before = storage.load_locked(db, owner)
    former_nation = nation_state.nation_id(character)
    if (
        QUEST not in before["running"]
        or QUEST in before["completed"]
        or OBJECTIVE in before["objectives"]
        or former_nation == 0
        or _hero(db, character)
    ):
        raise ValueError("Citizenship renunciation is unavailable")
    fee = price(character["level"])
    wallet_packet = _consume_wallet(db, account, fee)
    if (
        db.execute(
            "DELETE FROM character_chat_nations WHERE character_id=%s AND nation_id=%s "
            "RETURNING nation_id",
            (owner, former_nation),
        ).fetchone()
        is None
    ):
        raise ValueError("Citizenship changed before renunciation")

    now_ms = int(store.now().timestamp() * 1000)
    after = deepcopy(before)
    lifecycle.retain_activation(after)
    after["running"].remove(QUEST)
    after["completed"] = sorted(set(after["completed"]) | {QUEST})
    after["objectives"] = sorted(set(after["objectives"]) | {OBJECTIVE})
    after["tracking"] = [
        identity for identity in after["tracking"] if identity != QUEST
    ]
    after["completion_dates"][str(QUEST)] = now_ms
    after["recent"] = (after["recent"] + [{"id": QUEST, "date_ms": now_ms}])[-255:]
    if not storage.record_event(
        db,
        owner,
        f"native-nation-renunciation:{now_ms}",
        {
            "kind": "native_nation_renunciation",
            "quest_id": QUEST,
            "nation": former_nation,
            "kamas": fee,
        },
    ):
        raise ValueError("Citizenship renunciation already settled")
    storage.store(db, owner, after)
    packets = wire.changes(owner, before, after, [OBJECTIVE], [QUEST], now_ms)
    packets.append(wallet_packet)
    return dict(
        applied=True,
        packets=packets,
        nation_character=store.character(account, owner, db),
    )
