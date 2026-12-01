"""Al Howin's paid cauldron and exact owned Witch's Lair visit.

The native map identifies the cauldron and the entrance requires state 1536.
Its server-side morph and duration are unavailable. The local policy uses a
five-minute, character-owned authorization for quest credit only. It changes
no actor state, combat spell, or general dungeon entrance policy.
"""

from copy import deepcopy
import struct

from psycopg.types.json import Jsonb

from wakfu_server.maps import transport_criteria

from . import conversation, lifecycle, mission_progress, storage, wire
from .halouine_missions import CALENDAR, WINDOW


QUEST, INTRODUCTION = 632, 631
CAULDRON_OBJECTIVE, ENTRY_OBJECTIVE, WITCH_OBJECTIVE = 1450, 1448, 1376
SOURCE_MAP, CAULDRON, PORTAL, DESTINATION, LAIR = 527, 20180, 20179, 955, 443
DUNGEON, WITCH = 1000443, 2096
ROUTE = "legacy-map-443-20179-955"
PAYMENT = (10375, 4)
AUTHORIZATION_MS = 5 * 60 * 1000
DEFINITION_SHA256 = "b909bdd8e624b25c8632fe14e56c27711ce363c80eeed906ae52ad24552934c6"
POSITION = (63, 63, 1)
APPROACH = frozenset({(62, 63, 0), (63, 62, 0), (63, 64, 0), (64, 63, 0)})
ACTIVATION = struct.pack(">qHH", CAULDRON, 0, 0)
PAYMENT_KEY = "halouine:632:cauldron:"
ADMISSION_KEY = "halouine:632:admission:"
PAYLOAD = "02000000000b010000000d000001020f0000003f0000003f00010001010001000f00000002333900000000000101"


def _available(character, now_ms):
    return transport_criteria.evaluate(WINDOW, character, now_ms=now_ms)


def _definition(db):
    definition = lifecycle._native(db, (QUEST,)).get(QUEST)
    return (
        definition
        if definition is not None
        and conversation._digest(definition) == DEFINITION_SHA256
        else None
    )


def activate(db, character, before, *, now_ms):
    """Admit 632 after earned 631, including owners with older journal data."""
    if (
        INTRODUCTION not in before["completed"]
        or QUEST in before["completed"]
        or QUEST in before["running"]
        or not _available(character, now_ms)
    ):
        return before, []
    definition = _definition(db)
    if definition is None:
        return before, []
    after = deepcopy(before)
    after["running"] = sorted({*after["running"], QUEST})
    mission_progress.auto_track(after, QUEST)
    if not storage.record_event(
        db,
        character["id"],
        "halouine:632:opening",
        {
            "kind": "halouine_witch_hunt",
            "owner": character["id"],
            "prerequisite": INTRODUCTION,
        },
    ):
        raise ValueError("Witch Hunt opening receipt lacks its owner journal")
    storage.store(db, character["id"], after)
    return after, wire.changes(
        character["id"], before, after, [], [], now_ms, definitions={QUEST: definition}
    )


def _advance(db, store, character, before, definition, objective, now_ms):
    from .service import drain_rewards

    after, intents, objectives, completed = mission_progress.advance_objective(
        before, definition, objective, character=character, store=store, now_ms=now_ms
    )
    if not objectives:
        return []
    for quest, reward in intents:
        storage.claim_reward(db, character["id"], quest, "once", reward["d"], reward)
    storage.store(db, character["id"], after)
    packets = wire.changes(
        character["id"], before, after, objectives, completed, now_ms
    )
    if completed:
        packets.extend(drain_rewards(db, store, character))
    return packets


def _latest_payment(db, owner):
    row = db.execute(
        "SELECT payload FROM character_achievement_events WHERE character_id=%s "
        "AND starts_with(event_key,%s) "
        "ORDER BY (payload->>'sequence')::bigint DESC LIMIT 1",
        (owner, PAYMENT_KEY),
    ).fetchone()
    return None if row is None else row["payload"]


def _fresh_payment(db, owner, payment, now_ms):
    if (
        payment is None
        or payment.get("kind") != "halouine_cauldron"
        or payment["owner"] != owner
        or payment["source"] != [SOURCE_MAP, CAULDRON]
        or payment["items"] != list(PAYMENT)
        or not payment["paid_at_ms"] <= now_ms < payment["expires_at_ms"]
    ):
        return False
    return (
        db.execute(
            "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
            (owner, f"{ADMISSION_KEY}{payment['sequence']}"),
        ).fetchone()
        is None
    )


def recognizes(map_id, body):
    return map_id == SOURCE_MAP and body == ACTIVATION


def _source():
    from wakfu_server import native_catalog
    from wakfu_server.paths import DATA_ROOT

    row = native_catalog.record(
        DATA_ROOT / "native-map-objects.json", "$", str(CAULDRON)
    )
    if (
        row is None
        or row.get("id") != CAULDRON
        or row.get("map_id") != SOURCE_MAP
        or row.get("type") != "GenericActivableInteractiveElement"
        or tuple(row[axis] for axis in "xyz") != POSITION
        or row.get("payload_hex") != PAYLOAD
    ):
        raise ValueError("The installed cauldron changed")


def interact(store, account, generation, location, body, *, loaded, blocked):
    """Debit exact native pieces and issue a private authorization, atomically."""
    from wakfu_server.ecology_feedback import information
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.native_generic_rewards import _payment
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    ignored = dict(applied=False, character=location, packets=[], completed=[])
    now_ms = int(store.now().timestamp() * 1000)
    if not recognizes(location["map_id"], body) or not _available(location, now_ms):
        return ignored
    if not loaded or blocked:
        raise ValueError("Finish your current action before using the cauldron")
    _source()
    owner = location["id"]
    with store.connection() as db:
        _leased_owner(store, db, account, generation, location)
        _guard(db, owner)
        now = store.now()
        now_ms = int(now.timestamp() * 1000)
        _idle(db, owner, now)
        character = store.character(account, owner, db)
        if (
            (character["map_id"], character["instance_id"]) != (SOURCE_MAP, 0)
            or any(character[axis] != location[axis] for axis in "xyz")
            or tuple(character[axis] for axis in "xyz") not in APPROACH
            or not _available(character, now_ms)
        ):
            raise ValueError("Use the cauldron from its adjacent public floor")
        before = storage.load_locked(db, owner)
        definition = _definition(db)
        if (
            definition is None
            or INTRODUCTION not in before["completed"]
            or QUEST in before["completed"]
        ):
            return ignored
        before, packets = activate(db, character, before, now_ms=now_ms)
        prior = _latest_payment(db, owner)
        if _fresh_payment(db, owner, prior, now_ms):
            return dict(
                ignored,
                handled=True,
                character=character,
                packets=packets
                + [information("Your cauldron authorization is already active.")],
            )
        character, payment_packets, _ = _payment(
            db, store, character, {"group_cod": PAYMENT[0], "group_coe": PAYMENT[1]}
        )
        sequence = 0 if prior is None else prior["sequence"] + 1
        if not storage.record_event(
            db,
            owner,
            f"{PAYMENT_KEY}{sequence}",
            {
                "kind": "halouine_cauldron",
                "owner": owner,
                "sequence": sequence,
                "source": [SOURCE_MAP, CAULDRON],
                "items": list(PAYMENT),
                "paid_at_ms": now_ms,
                "expires_at_ms": now_ms + AUTHORIZATION_MS,
            },
        ):
            raise ValueError("Paid cauldron authorization already exists")
        packets.extend(payment_packets)
        packets.extend(
            _advance(
                db, store, character, before, definition, CAULDRON_OBJECTIVE, now_ms
            )
        )
        packets.append(
            information(
                "The cauldron is ready. Enter a fresh Witch's Lair visit within five minutes."
            )
        )
        return dict(applied=True, character=character, packets=packets, completed=[])


def admit(db, store, session, resolved):
    """Consume a paid claim only in a fresh committed native admission."""
    route = resolved["route"]
    if (
        (
            route.key,
            route.entry_map_id,
            route.entry_object_id,
            route.destination_id,
            route.start_map_id,
        )
        != (ROUTE, SOURCE_MAP, PORTAL, DESTINATION, LAIR)
        or session["definition_id"] != DUNGEON
        or session["reused"]
        or session.get("transition") is None
    ):
        return
    now_ms = int(store.now().timestamp() * 1000)
    if not transport_criteria.evaluate(CALENDAR, {}, now_ms=now_ms):
        return
    owners = db.execute(
        "SELECT o.event_id,o.character_id,c.account_id FROM dungeon_transition_outbox o "
        "JOIN dungeon_instance_members m USING(instance_id,character_id,party_id) "
        "JOIN characters c ON c.id=o.character_id AND c.instance_id=o.destination_instance_id "
        "AND c.map_id=o.destination_map_id WHERE o.instance_id=%s AND o.party_id=%s "
        "AND o.transition_revision=%s AND o.transition_kind='enter' AND o.status='pending' "
        "AND o.source_instance_id=0 AND o.source_map_id=%s AND o.destination_map_id=%s "
        "AND o.destination_instance_id=o.instance_id AND m.status='active' "
        "AND m.session_generation=o.session_generation AND c.deleted_at IS NULL ORDER BY o.character_id",
        (
            session["instance_id"],
            session["party_id"],
            session["revision"],
            SOURCE_MAP,
            LAIR,
        ),
    ).fetchall()
    # Heroes have no independent owner outbox in this transition.
    if {row["character_id"] for row in owners} != set(session["members"]):
        return
    for row in owners:
        owner = row["character_id"]
        payment = _latest_payment(db, owner)
        if not _fresh_payment(db, owner, payment, now_ms):
            continue
        character = store.character(row["account_id"], owner, db)
        if not _available(character, now_ms):
            continue
        before = storage.load_locked(db, owner)
        definition = _definition(db)
        if (
            definition is None
            or QUEST not in before["running"]
            or CAULDRON_OBJECTIVE not in before["objectives"]
        ):
            continue
        # A failed previous visit can be replaced by a newly paid visit. Keep
        # the first entry objective, but bind the new visit independently.
        if not storage.record_event(
            db,
            owner,
            f"{ADMISSION_KEY}{payment['sequence']}",
            {
                "kind": "halouine_witch_admission",
                "owner": owner,
                "instance_id": session["instance_id"],
                "transition_id": row["event_id"],
                "source": [SOURCE_MAP, PORTAL, DESTINATION, LAIR],
            },
        ):
            continue
        packets = _advance(
            db, store, character, before, definition, ENTRY_OBJECTIVE, now_ms
        )
        if packets:
            db.execute(
                "UPDATE dungeon_transition_outbox SET mission_packets=mission_packets || %s "
                "WHERE event_id=%s AND status='pending'",
                (
                    Jsonb([[opcode, body.hex()] for opcode, body in packets]),
                    row["event_id"],
                ),
            )


def settle(db, store, character, event):
    """Credit only a qualified main final with the original Witch in the paid visit."""
    instance_id = character.get("instance_id", 0)
    if (
        event["completed_dungeon_id"] != DUNGEON
        or character["map_id"] != LAIR
        or instance_id <= 0
        or event["original_breeds"] != [WITCH]
    ):
        return []
    now_ms = int(store.now().timestamp() * 1000)
    if not _available(character, now_ms):
        return []
    owner = character["id"]
    final = db.execute(
        """
        SELECT o.event_id FROM dungeon_room_encounters e
        JOIN dungeon_instances i USING(instance_id)
        JOIN dungeon_room_runs r USING(instance_id)
        JOIN combat_fights f ON f.id=e.fight_id
        JOIN combat_fight_participants p ON p.fight_id=f.id AND p.character_id=%s
          AND p.account_id=%s AND p.team=e.player_team
        JOIN dungeon_instance_members m ON m.instance_id=i.instance_id
          AND m.character_id=p.character_id AND m.party_id=i.party_id
        JOIN dungeon_transition_outbox o ON o.instance_id=i.instance_id
          AND o.character_id=m.character_id AND o.party_id=i.party_id
        JOIN character_achievement_events paid ON paid.character_id=o.character_id
          AND starts_with(paid.event_key,%s)
          AND paid.payload @> jsonb_build_object(
            'kind','halouine_witch_admission','owner',p.character_id,
            'instance_id',i.instance_id,'transition_id',o.event_id,
            'source',jsonb_build_array(%s,%s,%s,%s))
        WHERE e.fight_id=%s AND i.instance_id=%s AND i.context_route_key=%s
          AND i.entry_map_id=%s AND i.entry_object_id=%s AND i.entry_destination_id=%s
          AND i.start_map_id=%s AND i.definition_id=%s
          AND o.transition_kind='enter' AND o.source_map_id=i.entry_map_id AND o.source_instance_id=0
          AND o.destination_map_id=i.start_map_id AND o.destination_instance_id=i.instance_id
          AND f.status='finished' AND f.fight_kind='pve'
          AND e.status='victory' AND e.encounter_scope='main'
          AND r.status='completed' AND e.room_order=jsonb_array_length(r.rooms)
          AND e.result @> '{"victory":true,"completed":true}'::jsonb
          AND e.result->'qualified' IS DISTINCT FROM 'false'::jsonb
        """,
        (
            owner,
            character["account_id"],
            ADMISSION_KEY,
            SOURCE_MAP,
            PORTAL,
            DESTINATION,
            LAIR,
            event["fight_id"],
            instance_id,
            ROUTE,
            SOURCE_MAP,
            PORTAL,
            DESTINATION,
            LAIR,
            DUNGEON,
        ),
    ).fetchone()
    if final is None:
        return []
    before = storage.load_locked(db, owner)
    definition = _definition(db)
    if (
        definition is None
        or QUEST not in before["running"]
        or not {CAULDRON_OBJECTIVE, ENTRY_OBJECTIVE} <= set(before["objectives"])
    ):
        return []
    if not storage.record_event(
        db,
        owner,
        f"halouine:632:victory:{instance_id}",
        {
            "kind": "halouine_witch_final",
            "owner": owner,
            "instance_id": instance_id,
            "fight_id": event["fight_id"],
            "transition_id": final["event_id"],
            "breed": WITCH,
        },
    ):
        return []
    return _advance(db, store, character, before, definition, WITCH_OBJECTIVE, now_ms)
