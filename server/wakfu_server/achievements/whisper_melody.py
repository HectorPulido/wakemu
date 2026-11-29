"""Owner-scoped local Whisperer audience and note discovery on installed floors."""

from copy import deepcopy
import struct

from wakfu_server import dungeon_achievement_authority, dungeon_criteria

from . import (
    mission_dependencies,
    mission_progress,
    mission_toolkit,
    native_effective_eligibility,
    storage,
)

PROFILE = "eliocalypse-four-whisper-melody"
MURMURASA, MELODY = 694, 4826
SHUSH = 20284
PRISON_MAP, CONSOLE = 1299, 16460
PRISON_BODY = struct.pack(">qHH", CONSOLE, 0, 0)
PRISON_APPROACH = (-2, 0, 0)
PRISON_ENTRY = (1295, 16254, 938)
AUDIENCES = (
    (
        4826,
        9968,
        9969,
        "The prison keeper tells you that the old melody survives in the stone chambers. Start with the trouble in Grampar.",
    ),
    (
        4830,
        9996,
        9997,
        "The prison keeper confirms the danger you reported and directs you back to the Embashy before your next journey.",
    ),
)
ROOM_MAP = 452
LAST = (1297, 56, -119, -1)
FINAL_INSPECTION = (-62, -99, 0)
FALSE_ROOM, TRUE_ROOM = (-26, -95, 0), (-62, -95, 0)
STONES = {
    (1298, -75, -62, 30): (1465, (-28, 12, 0)),
    (1295, -169, -14, -30): (1466, (-28, -24, 0)),
    (1295, -266, 27, -80): (1467, (-28, -59, 0)),
    (1298, -5, -97, 20): (1468, (8, 12, 0)),
    (1295, -134, -106, -6): (1469, (9, -24, 0)),
    (1295, -213, -55, -80): (1470, (8, -60, 0)),
    (1297, 19, -110, -3): (1471, (10, -95, 0)),
}


def coordinate(character):
    return tuple(character[k] for k in "xyz")


def enabled(db):
    return (
        db.execute(
            "SELECT 1 FROM mission_toolkit_active a JOIN mission_toolkit_profiles p USING(profile_id,version) "
            "WHERE a.profile_id=%s AND p.native_revision=(SELECT revision FROM native_quest_metadata_releases "
            "ORDER BY imported_at DESC LIMIT 1)",
            (PROFILE,),
        ).fetchone()
        is not None
    )


def native_definition(db, identity):
    row = db.execute(
        "SELECT data FROM native_quest_metadata_definitions WHERE definition_id=%s AND "
        "revision=(SELECT revision FROM native_quest_metadata_releases ORDER BY imported_at DESC LIMIT 1)",
        (identity,),
    ).fetchone()
    if row is None or row["data"]["native"]["d"] != identity:
        raise ValueError("The installed Whisperer achievement is unavailable")
    return row["data"]["native"]


def record_arrival(db, source, saved, route):
    """Called only after the exact installed endpoint passed the transport check."""
    if (
        source["map_id"],
        route.get("interactive_element_id"),
        route.get("destination_id"),
    ) != PRISON_ENTRY or saved["map_id"] != PRISON_MAP:
        return
    if enabled(db):
        storage.record_event(
            db,
            saved["id"],
            "whisper-prison-audience:entered",
            dict(
                owner=saved["id"],
                source=list(PRISON_ENTRY),
                destination=[PRISON_MAP, 0, 0, 0, 0],
            ),
        )


def advance(db, store, owner, before, quest, objective, key, proof):
    definition = native_definition(db, quest)
    now_ms = int(store.now().timestamp() * 1000)
    result = mission_progress.advance_objective(
        before, definition, objective, character=owner, store=store, now_ms=now_ms
    )
    if not result[2]:
        return []
    if not storage.record_event(db, owner["id"], key, proof):
        raise ValueError("Whisperer receipt has no matching objective")
    definitions = {quest: definition}
    links = ()
    if quest == MELODY and objective == 9969:
        profile = mission_toolkit.get_profile(db, PROFILE)
        links = tuple(
            (row["parent_quest_id"], row["objective_id"], row["child_quest_id"])
            for row in profile["links"]
            if row["parent_quest_id"] == quest
            and row["child_quest_id"] in before["completed"]
        )
        if links:
            definitions.update(mission_toolkit.definitions(db, profile))
    return mission_dependencies.settle(
        db, store, owner, before, result, definitions, links, now_ms=now_ms
    )["packets"]


def _audience_stage(journal):
    return next(
        (
            (quest, objective, text)
            for quest, prereq, objective, text in AUDIENCES
            if quest in journal["running"]
            and prereq in journal["objectives"]
            and objective not in journal["objectives"]
        ),
        None,
    )


def offers_public_audience(db, character):
    """Choose the public console visit only for an outstanding qualified audience."""
    if (
        character["map_id"] != PRISON_ENTRY[0]
        or character.get("instance_id", 0) != 0
        or not enabled(db)
    ):
        return False
    row = db.execute(
        "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
        (character["id"],),
    ).fetchone()
    if row is None:
        return False
    journal = row["snapshot"]
    return 4873 not in journal["running"] and _audience_stage(journal) is not None


def audience(store, account, generation, location, body):
    from wakfu_server import environment_interactions, world_static
    from wakfu_server.ecology_feedback import information
    from wakfu_server.paid_containers import _leased_owner

    if (
        location["map_id"] != PRISON_MAP
        or location["instance_id"] != 0
        or body != PRISON_BODY
    ):
        return None
    with store.connection() as db:
        _leased_owner(store, db, account, generation, location)
        owner = store.character(account, location["id"], db)
        if (
            not enabled(db)
            or not db.execute(
                "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                (owner["id"], "whisper-prison-audience:entered"),
            ).fetchone()
        ):
            return None
        journal = storage.load_locked(db, owner["id"])
        stage = _audience_stage(journal)
        if not stage:
            return None
        environment_interactions._guard(db, owner["id"])
        if (owner["map_id"], owner["instance_id"], coordinate(owner)) != (
            PRISON_MAP,
            0,
            PRISON_APPROACH,
        ):
            raise ValueError("Approach the prison keeper's console")
        source = world_static.interaction(owner, body)
        if (source["id"], source["type"]) != (
            CONSOLE,
            "GenericActivableInteractiveElement",
        ):
            raise ValueError("The prison keeper's console is unavailable")
        quest, objective, text = stage
        packets = advance(
            db,
            store,
            owner,
            journal,
            quest,
            objective,
            f"whisper-prison-audience:{objective}",
            dict(
                owner=owner["id"],
                map_id=PRISON_MAP,
                source_id=CONSOLE,
                objective_id=objective,
            ),
        )
        return [information(text), *packets]


def _note(db, store, owner, before, objective, source):
    native = native_definition(db, MURMURASA)
    goals = {row["d"]: row for row in native["cjJ"]}
    if (
        native["aqb"] is not True
        or set(goals) != set(range(1465, 1472))
        or objective not in goals
    ):
        raise ValueError("The original seven-note achievement changed")
    if objective in before["objectives"] or MURMURASA in before["completed"]:
        return []
    now = int(store.now().timestamp() * 1000)
    authority = dungeon_achievement_authority.queries_from_state(before, now_ms=now)
    if not all(
        dungeon_criteria.evaluate(store, expr, character=owner, queries=authority)
        for expr in (
            native_effective_eligibility.criterion(native),
            *native_effective_eligibility.objective_criteria(native, goals[objective]),
        )
    ):
        return []
    after = deepcopy(before)
    after["objectives"] = sorted(set(after["objectives"]) | {objective})
    rewards, completed = [], []
    if set(goals) <= set(after["objectives"]):
        after["completed"] = sorted(set(after["completed"]) | {MURMURASA})
        after["completion_dates"][str(MURMURASA)] = now
        after["recent"] = (after["recent"] + [dict(id=MURMURASA, date_ms=now)])[-255:]
        after["running"] = [q for q in after["running"] if q != MURMURASA]
        after["tracking"] = [q for q in after["tracking"] if q != MURMURASA]
        completed = [MURMURASA]
        rewards = [(MURMURASA, row) for row in native["cjK"]]
    if not storage.record_event(
        db,
        owner["id"],
        f"whisper-note:{objective}",
        dict(owner=owner["id"], source=list(source), map_id=ROOM_MAP),
    ):
        raise ValueError("Whisperer note receipt has no matching journal entry")
    return mission_dependencies.settle(
        db,
        store,
        owner,
        before,
        (after, rewards, [objective], completed),
        {MURMURASA: native},
        (),
        now_ms=now,
    )["packets"]


def after_emote(db, store, account, generation, character, emote_id):
    """Run only from an accepted Shush performed in the exact physical scene."""
    from wakfu_server import mission_transport
    from wakfu_server.ecology_feedback import information

    source = (character["map_id"], *coordinate(character))
    inside = source == (ROOM_MAP, *FINAL_INSPECTION)
    if (
        emote_id != SHUSH
        or character["instance_id"]
        or (source not in STONES and source != LAST and not inside)
    ):
        return None, []
    if not enabled(db):
        return None, []
    owner = store.character(account, character["id"], db)
    if (owner["map_id"], owner["instance_id"], *coordinate(owner)) != (
        source[0],
        0,
        *source[1:],
    ):
        return None, []
    before = storage.load_locked(db, owner["id"])
    objectives = set(before["objectives"])
    if MELODY not in before["running"] or 9970 not in objectives:
        return None, []
    if inside:
        if (
            9972 not in objectives
            or not db.execute(
                "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                (owner["id"], "whisper-note:last-access"),
            ).fetchone()
        ):
            return None, []
        return None, advance(
            db,
            store,
            owner,
            before,
            MELODY,
            9973,
            "whisper-note:last-read",
            dict(owner=owner["id"], source_id=32791, position=FINAL_INSPECTION),
        )
    if source == LAST:
        target = TRUE_ROOM if 9972 in objectives else FALSE_ROOM
        objective = None
    else:
        objective, target = STONES[source]
    saved, packets = mission_transport.public_transition_locked(
        db,
        store,
        account,
        generation,
        owner,
        dict(map_id=ROOM_MAP, instance_id=0, **dict(zip("xyz", target, strict=True))),
    )
    before = storage.load_locked(db, owner["id"])
    if objective is not None:
        packets.extend(_note(db, store, saved, before, objective, source))
    elif target == FALSE_ROOM:
        packets.extend(
            advance(
                db,
                store,
                saved,
                before,
                MELODY,
                10086,
                "whisper-note:last-found",
                dict(owner=owner["id"], source=list(source), map_id=ROOM_MAP),
            )
        )
        packets.append(
            information("The final note is blocked. Report this chamber to Pandora.")
        )
    else:
        storage.record_event(
            db,
            owner["id"],
            "whisper-note:last-access",
            dict(owner=owner["id"], map_id=ROOM_MAP, position=TRUE_ROOM),
        )
        packets.append(
            information("Approach the stele and use Shush to listen to the last note.")
        )
    return saved, packets
