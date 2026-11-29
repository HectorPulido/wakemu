"""Local Milo correspondence and settlement of the earned Nox report."""

from psycopg.types.json import Jsonb

from wakfu_server.achievements import mission_toolkit, storage
from wakfu_server.dungeon_achievement_authority import queries_from_state
from wakfu_server.misty_isle_assault import VICTORY_KINDS, VICTORY_RECEIPT
from wakfu_server.simple_item_actions import _idle


COMMAND = "!supplies secret"
MILO = (1423, 0, 22, 8, -19)
QUEST, LETTER, VICTORY, REPORT = 5464, 11230, 11231, 11232
STORY_VICTORY = 11467


def _position(owner):
    if owner is None:
        return None
    return tuple(owner[key] for key in ("map_id", "instance_id", "x", "y", "z"))


def _settle(db, store, owner, objective, **facts):
    token = f"misty-isle-secret:{objective}"
    packets = mission_toolkit.settle(
        db, store, owner, token, "generic_action_completed", objective
    )
    state = storage.load_locked(db, owner["id"])
    if objective not in state["objectives"] or (
        objective == REPORT and QUEST not in state["completed"]
    ):
        raise ValueError("Milo could not record this report.")
    if not storage.record_event(
        db,
        owner["id"],
        token,
        dict(quest_id=QUEST, objective_id=objective, map_id=MILO[0], **facts),
    ):
        raise ValueError("Milo has already recorded this report.")
    return packets


def _nox_victory(db, owner):
    receipt = db.execute(
        "SELECT payload FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s AND payload @> %s",
        (
            owner["id"],
            VICTORY_RECEIPT,
            Jsonb(
                {
                    "schema": "owned-quest-source-encounters-v1",
                    "owner": owner["id"],
                    "source_object": 35256,
                }
            ),
        ),
    ).fetchone()
    if receipt is None:
        return None
    facts = receipt["payload"]
    key, original, fight_id = (
        facts.get(k) for k in ("group_key", "original_actor_ids", "fight_id")
    )
    if (
        facts.get("kind") not in VICTORY_KINDS
        or type(key) is not list
        or len(key) != 3
        or key[:2] != [1448, 0]
        or type(key[2]) is not int
        or key[2] <= 0
        or type(original) is not list
        or len(original) != 1
        or type(original[0]) is not int
        or original[0] >= 0
        or type(fight_id) is not int
        or fight_id <= 0
    ):
        return None
    defeated = db.execute(
        "SELECT 1 FROM combat_fights f JOIN combat_fight_participants p ON p.fight_id=f.id "
        "JOIN combat_groups g ON (g.map_id,g.instance_id,g.group_id)=(1448,0,%s) "
        "WHERE f.id=%s AND f.status='finished' AND g.status='defeated' "
        "AND p.character_id=%s AND p.account_id=%s AND g.members @> %s",
        (
            key[2],
            fight_id,
            owner["id"],
            owner["account_id"],
            Jsonb([{"id": original[0], "ref": 5718}]),
        ),
    ).fetchone()
    return fight_id if defeated is not None else None


def receive(store, account_id, generation, character, text, *, loaded, blocked):
    command = " ".join(text.lower().split())
    if command not in (COMMAND, f"{COMMAND} letter", f"{COMMAND} report"):
        raise ValueError(f"Use {COMMAND} to see Milo's next letter report.")
    approach = "Stand by Milo at (22, 8) in expedition headquarters."
    if not loaded or blocked or _position(character) != MILO:
        raise ValueError(approach)
    with store.connection() as db:
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character["id"], selected=True)
        owner = store.character(account_id, character["id"], db)
        if _position(owner) != MILO:
            raise ValueError(approach)
        state = storage.load_locked(db, owner["id"])
        objectives = set(state["objectives"])
        if QUEST in state["completed"]:
            return [], ["Read the letter Milo gave you once the assault is complete."]
        if LETTER not in objectives:
            if (
                owner["level"] < 230
                or 11253 not in objectives
                or not queries_from_state(state)["IsAchievementActive"](5336)
            ):
                raise ValueError(
                    "Bring the expedition its field report before asking about the letter."
                )
            if command != f"{COMMAND} letter":
                return [], [
                    f"Use {COMMAND} letter to ask Milo about the correspondence."
                ]
            _idle(db, owner["id"], store.now())
            packets = _settle(db, store, owner, LETTER, action="letter")
            return packets, [
                "Find Nox during the expedition assault, then report back here."
            ]
        if command != f"{COMMAND} report":
            return [], [
                f"After the assault, use {COMMAND} report here to report Nox's defeat."
            ]
        if QUEST not in state["running"] or STORY_VICTORY not in objectives:
            raise ValueError("Defeat Nox during your expedition assault first.")
        _idle(db, owner["id"], store.now())
        fight_id = _nox_victory(db, owner)
        if fight_id is None:
            raise ValueError("Milo needs your expedition's actual Nox victory report.")
        packets = []
        if VICTORY not in objectives:
            packets.extend(
                _settle(
                    db, store, owner, VICTORY, action="nox-victory", fight_id=fight_id
                )
            )
        packets.extend(
            _settle(db, store, owner, REPORT, action="report", fight_id=fight_id)
        )
        return packets, [
            "Milo filed your victory report. Read the recovered letter once the assault is complete."
        ]
