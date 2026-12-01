"""Timed character participation in the five shared Misty Isle openings."""

from copy import deepcopy
import struct

from wakfu_server.misty_sanctuary_crucibles import MAP_ID, OPEN_DURATION

from . import lifecycle, mission_progress, storage, wire

PARENT_QUEST = 5332
# Collector: (installed timed mission, objective, original golem reference).
MISSIONS = {
    35125: (5469, 11329, 5663),
    35126: (5470, 11330, 5753),
    35127: (5471, 11331, 5754),
    35128: (5472, 11332, 5755),
    35129: (5473, 11333, 5756),
}
DEFINITIONS = frozenset(mission for mission, _, _ in MISSIONS.values())
MONSTERS = frozenset(monster for _, _, monster in MISSIONS.values())


def _definition(db, object_id):
    identity, objective, _ = MISSIONS[object_id]
    row = db.execute(
        "SELECT data->'native' AS definition FROM native_quest_metadata_definitions "
        "WHERE revision=(SELECT revision FROM native_quest_metadata_releases "
        "ORDER BY imported_at DESC LIMIT 1) AND definition_id=%s",
        (identity,),
    ).fetchone()
    native = {} if row is None else row["definition"]
    if (
        native.get("d") != identity
        or native.get("native_class") != "aJM"
        or native.get("aqb") is not False
        or native.get("aeV") != 4
        or native.get("bwX") != PARENT_QUEST
        or native.get("cjG") != 921
        or native.get("cjN") is not True
        or native.get("cjP") != 245
        or native.get("cjL") != int(OPEN_DURATION.total_seconds())
        or native.get("cjK") != []
        or len(native.get("cjJ", ())) != 1
        or native["cjJ"][0].get("d") != objective
        or native["cjJ"][0].get("ckf") != []
    ):
        raise ValueError("Sanctuary mission lost its native timed objective")
    return native


def _reset(state, identity, objective):
    lifecycle.reset(state, identity)
    state["completed"] = [value for value in state["completed"] if value != identity]
    state["completion_dates"].pop(str(identity), None)
    state["objectives"] = [value for value in state["objectives"] if value != objective]
    state["tracking"] = [value for value in state["tracking"] if value != identity]
    state["recent"] = [row for row in state["recent"] if row["id"] != identity]


def _millis(time):
    return int(time.timestamp() * 1000)


def project(db, state, character_id):
    """Give the native journal the shared opening timestamp after reselection."""
    if character_id is None or not DEFINITIONS.intersection(
        set(state.get("active", ())) | set(state["running"])
    ):
        return state, {}
    rows = db.execute(
        "SELECT DISTINCT ON (object_id) object_id,opened_at, "
        "clock_timestamp() < opened_at + INTERVAL '1 hour' AS live "
        "FROM misty_sanctuary_participations WHERE character_id=%s "
        "ORDER BY object_id,opening_id DESC",
        (character_id,),
    ).fetchall()
    dates = {}
    after = deepcopy(state)
    for row in rows:
        identity, objective, _ = MISSIONS[row["object_id"]]
        if row["live"]:
            dates[identity] = _millis(row["opened_at"])
        elif identity in after["completed"]:
            lifecycle.reset(after, identity)
        else:
            _reset(after, identity, objective)
    return after, dates


def synchronize(db, character_id, state):
    """Expire armed missions on authoritative journal bootstrap."""
    after, _ = project(db, state, character_id)
    if after != state:
        storage.store(db, character_id, after)
    return after


def admit(db, store, character, object_id, opening_id, *, allow_support=False):
    """Start a matching mission inside normal authenticated combat admission."""
    from wakfu_server import misty_sanctuary_controller

    from .service import _owner

    if (
        type(object_id) is not int
        or object_id not in MISSIONS
        or type(opening_id) is not int
        or opening_id <= 0
    ):
        raise ValueError("Missing sanctuary opening authority")
    if not misty_sanctuary_controller.chamber_at(character, object_id):
        raise ValueError("Sanctuary encounters require an eligible nearby owner")
    _owner(db, character)
    before = storage.load_locked(db, character["id"])
    opening = db.execute(
        "SELECT opened_at FROM misty_sanctuary_crucibles "
        "WHERE object_id=%s AND opening_id=%s FOR SHARE",
        (object_id, opening_id),
    ).fetchone()
    now = store.now()
    opened = None if opening is None else opening["opened_at"]
    if opened is None or not opened <= now < opened + OPEN_DURATION:
        raise ValueError("This sanctuary opening has expired")
    if PARENT_QUEST not in before["completed"]:
        if allow_support:
            return []
        raise ValueError("Complete the Misty Isle opening before leading a sanctuary")
    mission, objective, _ = MISSIONS[object_id]
    accepted = db.execute(
        "INSERT INTO misty_sanctuary_participations "
        "(object_id,opening_id,character_id,opened_at,admitted_at) VALUES (%s,%s,%s,%s,%s) "
        "ON CONFLICT DO NOTHING RETURNING opening_id",
        (object_id, opening_id, character["id"], opened, now),
    ).fetchone()
    if accepted is None:
        prior = db.execute(
            "SELECT won_fight_id FROM misty_sanctuary_participations "
            "WHERE object_id=%s AND opening_id=%s AND character_id=%s",
            (object_id, opening_id, character["id"]),
        ).fetchone()
        if prior is None or prior["won_fight_id"] is not None:
            raise ValueError("This sanctuary opening is already cleared.")
        return []
    definition = _definition(db, object_id)
    after = deepcopy(before)
    _reset(after, mission, objective)
    after["running"] = sorted({*after["running"], mission})
    mission_progress.auto_track(after, mission)
    storage.store(db, character["id"], after)
    # Publish a real cycle reset even if the previous opening ended completed.
    # The new Running flag must follow it on this same private packet stream.
    reset = (13205, struct.pack(">qi", character["id"], mission))
    packets = wire.changes(
        character["id"],
        before,
        after,
        [],
        [],
        _millis(now),
        definitions={mission: definition},
        already_reset=(mission,),
    )
    activation = (13312, struct.pack(">qi", character["id"], mission))
    if activation not in packets:
        packets.append(activation)
    track = (13371, struct.pack(">qiB", character["id"], mission, 1))
    if mission in after["tracking"] and track not in packets:
        packets.append(track)
    return [reset, *packets]


def battle_for_fight(db, fight_id):
    return db.execute(
        "SELECT object_id,opening_id,actor_id,monster_reference "
        "FROM misty_sanctuary_battles WHERE fight_id=%s",
        (fight_id,),
    ).fetchone()


def join(db, store, character, fight_id, original_monsters):
    """Admit an authenticated owner who joined the registered fight in placement."""
    if (character["map_id"], character["instance_id"]) != (MAP_ID, 0) or not any(
        row["ref"] in MONSTERS for row in original_monsters
    ):
        return []
    battle = battle_for_fight(db, fight_id)
    if battle is None:
        return []
    from wakfu_server import misty_sanctuary_controller

    if not misty_sanctuary_controller.enabled(db):
        raise ValueError("The sanctuary circuit is unavailable.")
    return admit(
        db,
        store,
        character,
        battle["object_id"],
        battle["opening_id"],
        allow_support=True,
    )


def _original_defeated(fight, monster):
    administrative_outcomes = [
        event for event in fight.events if event.get("kind") == "administrative_outcome"
    ]
    if administrative_outcomes:
        from wakfu_server.combat_test_commands import administrative_victory

        return all(
            administrative_victory(
                fight,
                account_id=event.get("account_id"),
                character_id=event.get("character_id"),
            )
            for event in administrative_outcomes
        )
    return any(
        event.get("kind") == "death" and event.get("actor_id") == monster
        for event in fight.events
    )


def settle(db, store, character, fight, original_monsters):
    """Credit only a durable winner from the exact registered opening and golem."""
    if (
        (character["map_id"], character["instance_id"]) != (MAP_ID, 0)
        or fight.phase != "finished"
        or type(fight.winner) is not int
        or fight.winner not in (0, 1)
        or not any(monster["ref"] in MONSTERS for monster in original_monsters)
    ):
        return []
    battle = battle_for_fight(db, fight.id)
    if battle is None or battle["object_id"] not in MISSIONS:
        return []
    mission, objective, reference = MISSIONS[battle["object_id"]]
    monster = battle["actor_id"]
    target = fight.actors.get(monster)
    actor = fight.actors.get(character["id"])
    if (
        battle["monster_reference"] != reference
        or sum(
            (row["id"], row["ref"]) == (monster, reference) for row in original_monsters
        )
        != 1
        or monster in getattr(fight, "native_summon_registrations", {})
        or target is None
        or target.controlled
        or target.team == fight.winner
        or target.hp != 0
        or not _original_defeated(fight, monster)
        or actor is None
        or not actor.controlled
        or actor.owner_id != character["account_id"]
        or actor.team != fight.winner
        or getattr(actor, "pve_withdrawn", False)
    ):
        return []
    from .service import _owner

    _owner(db, character)
    durable = db.execute(
        "SELECT f.status,f.fight_kind,p.team "
        "FROM combat_fights f JOIN combat_fight_participants p ON p.fight_id=f.id "
        "WHERE f.id=%s AND p.character_id=%s AND p.account_id=%s "
        "AND NOT EXISTS (SELECT 1 FROM combat_pve_withdrawals w "
        "WHERE w.fight_id=p.fight_id AND w.character_id=p.character_id)",
        (fight.id, character["id"], character["account_id"]),
    ).fetchone()
    if durable != {"status": "finished", "fight_kind": "pve", "team": fight.winner}:
        return []
    joined = db.execute(
        "SELECT opened_at,admitted_at,won_fight_id FROM misty_sanctuary_participations "
        "WHERE object_id=%s AND opening_id=%s AND character_id=%s FOR UPDATE",
        (battle["object_id"], battle["opening_id"], character["id"]),
    ).fetchone()
    now = store.now()
    if (
        joined is None
        or joined["won_fight_id"] is not None
        or not joined["admitted_at"] <= now < joined["opened_at"] + OPEN_DURATION
    ):
        return []
    before = storage.load_locked(db, character["id"])
    if mission not in before["running"] or PARENT_QUEST not in before["completed"]:
        return []
    native = _definition(db, battle["object_id"])
    now_ms = _millis(now)
    after, intents, objectives, completed = mission_progress.advance_objective(
        before, native, objective, character=character, store=store, now_ms=now_ms
    )
    if intents or objectives != [objective] or completed != [mission]:
        raise ValueError("Unexpected sanctuary mission settlement")
    db.execute(
        "UPDATE misty_sanctuary_participations SET won_fight_id=%s "
        "WHERE object_id=%s AND opening_id=%s AND character_id=%s",
        (fight.id, battle["object_id"], battle["opening_id"], character["id"]),
    )
    storage.store(db, character["id"], after)
    return wire.changes(
        character["id"],
        before,
        after,
        objectives,
        completed,
        now_ms,
        definitions={mission: native},
    )
