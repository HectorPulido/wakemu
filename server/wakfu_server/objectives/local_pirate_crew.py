"""Optional local pirate challenge independent of the archived seasonal island."""

import logging

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server.achievements import lifecycle, storage, wire
from wakfu_server.dungeon_runtime_config import canonical_hash
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy

DEFINITION = 4165
OBJECTIVE = 8652
VERSION = 1
POLICY = "wakemu.local-daily-hunter-pirate-crew-v1"
SETTING = "local_pirate_crew_v1"
SOURCE_TYPE, BINDING = "LocalHunterDockChallenge", "astrub-dock-pirate-crew-4165"
SOURCE_KIND, RECEIPT_KIND = "local_hunter_offer", "local_recurring_hunter_acceptance"
MINIMUM_LEVEL, CATEGORY = 51, 691
ANCHOR_MS, DAY_MS = 1475452800000, 86400000
ARCHIVE_SHA256 = "4bd63e9dcff236eceac6a50cab5c7ec18b2bcf629fc3c3cc7e5c1d27787ff562"
MAP, DOCK, POSITION = 527, 20236, (93, 2, 0)
FORMATION = ((5914, 65), (4905, 57), (4906, 57))
REWARDS = ((7793, 5, 21001, 20, False), (7794, 6, None, 732590, False))
CRITERION = "IsAchievementActive(4165) and not IsHero()"
LABEL = "Local Pirate Captain Challenge"
USAGE = "Ask Magnum about the local pirate challenge with !localhunt pirate accept."
DIRECTIONS = (
    "Head to Astrub's lower dock at (93, 2, 0) and use !localhunt pirate challenge "
    "to face the captain and both crew members."
)
LOGGER = logging.getLogger(__name__)


def binding():
    from wakfu_server.achievements import source_quest_encounters

    return next(
        (
            row
            for row in source_quest_encounters._all_bindings()
            if row["id"] == BINDING
        ),
        None,
    )


def enabled(db):
    from wakfu_server.achievements import source_quest_encounters

    setting = db.execute(
        "SELECT value FROM settings WHERE name=%s", (SETTING,)
    ).fetchone()
    if setting is None or setting["value"] != {"enabled": True, "policy": POLICY}:
        return False
    row = binding()
    return row is not None and source_quest_encounters._publication(db, row) is not None


def validate_binding(row, definition):
    if (
        row["id"] != BINDING
        or (row["quest_id"], row["objective_id"]) != (DEFINITION, OBJECTIVE)
        or row["source"] != dict(id=DOCK, map_id=MAP, type=SOURCE_TYPE, auto=False)
        or row["mode"] != "encounter"
        or row["scenario"] is not None
        or row["native_occupation_ms"] != 0
        or row["approaches"] != [list(POSITION)]
        or row["roster"] != [{"reference": ref, "count": 1} for ref, _ in FORMATION]
        or row["action"] != {"criterion": CRITERION, "effects": []}
        or canonical_hash(definition) != ARCHIVE_SHA256
    ):
        raise ValueError("The local pirate challenge differs from its reviewed source")


def validate_terrain():
    from wakfu_server import monsters, world_static
    from wakfu_server.achievements.source_quest_encounters import (
        ordinary_source_formation,
    )
    from wakfu_server.combat_actor_snapshot import native_actor_catalog
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_sn_path import NativeSnColumns

    dock = next((row for row in world_static.objects(MAP) if row["id"] == DOCK), None)
    if dock is None or (dock["type"], dock["x"], dock["y"], dock["z"]) != (
        "Boat",
        95,
        5,
        6,
    ):
        raise ValueError("The local pirate challenge lost its actual Astrub dock")
    for ref, level in FORMATION:
        native = monsters.reference(ref)
        if (
            native is None
            or native["min_level"] != level
            or not native["native_abilities"]
        ):
            raise ValueError(
                "The local pirate challenge lost its ordinary pirate stock"
            )
    ordinary_source_formation(
        published_geometry(MAP),
        POSITION,
        [ref for ref, _ in FORMATION],
        native_actor_catalog(),
        set(),
        NativeSnColumns.from_published(MAP),
    )


def valid_formation(members):
    return [
        (item.get("ref"), item.get("level"), item.get("effective_level"))
        for item in members
    ] == [(reference, level, level) for reference, level in FORMATION]


def active_groups(db, groups):
    """Hide expired personal groups without changing ordinary group state."""
    from .environmental_recurring_storage import _now

    candidates = {
        group["key"]: f"quest-source-actor:{-group['members'][0]['id']}"
        for group in groups
        if valid_formation(group["members"])
        and type(group["members"][0].get("id")) is int
        and group["members"][0]["id"] < 0
    }
    if not candidates:
        return groups
    receipts = {
        row["event_key"]: row["payload"]
        for row in db.execute(
            "SELECT event_key,payload FROM character_achievement_events WHERE event_key=ANY(%s) "
            "AND payload->>'binding'=%s",
            (list(candidates.values()), BINDING),
        )
    }
    if not receipts:
        return groups
    period = (_now(db) - ANCHOR_MS) // DAY_MS if enabled(db) else -1
    return [
        group
        for group in groups
        if (key := candidates.get(group["key"])) not in receipts
        or (
            receipts[key].get("group_key") == list(group["key"])
            and receipts[key].get("members") == list(group["members"])
            and receipts[key].get("pirate_acceptance", {}).get("period") == period
        )
    ]


def load(db, contract, targets, rewards):
    archive = lifecycle._native(db, (DEFINITION,)).get(DEFINITION)
    if (
        archive is None
        or canonical_hash(archive) != ARCHIVE_SHA256
        or tuple(
            contract[k]
            for k in (
                "definition_id",
                "version",
                "objective_id",
                "minimum_level",
                "required_distinct",
                "anchor_ms",
                "period_ms",
                "cooldown_ms",
            )
        )
        != (
            DEFINITION,
            VERSION,
            OBJECTIVE,
            MINIMUM_LEVEL,
            len(FORMATION),
            ANCHOR_MS,
            DAY_MS,
            0,
        )
        or {item["boss_reference"] for item in targets} != {ref for ref, _ in FORMATION}
        or tuple(
            tuple(
                item[k]
                for k in (
                    "reward_id",
                    "native_type",
                    "reference",
                    "amount",
                    "native_flag",
                )
            )
            for item in rewards
        )
        != REWARDS
    ):
        raise ValueError("The local pirate challenge differs from its archived payout")
    return {"native_reward_order": tuple(reward[0] for reward in REWARDS)}


def receipt_key(period):
    return f"local-hunter:pirate-crew:{period}:accept"


def receipt_fact(character, period):
    from wakfu_server import weekly_hunter_npc

    return dict(
        kind=RECEIPT_KIND,
        source_kind=SOURCE_KIND,
        policy=POLICY,
        definition_id=DEFINITION,
        version=VERSION,
        period_index=period,
        real_level=character["level"],
        character_id=character["id"],
        account_id=character["account_id"],
        actor_id=weekly_hunter_npc.ACTOR,
        source_reference=weekly_hunter_npc.REFERENCE,
        action_id=weekly_hunter_npc.ACTION,
    )


def validate_acceptance(db, character, contract, fact, *, key, accepted_at):
    period = contract.period(accepted_at)
    if (
        period is None
        or not enabled(db)
        or key != receipt_key(period)
        or fact != receipt_fact(character, period)
    ):
        raise ValueError("Missing the authenticated local pirate challenge offer")


def current_scope(db, character):
    from .environmental_recurring_storage import _now

    now = _now(db)
    if now < ANCHOR_MS or not enabled(db):
        return None
    period = (now - ANCHOR_MS) // DAY_MS
    key = receipt_key(period)
    saved = db.execute(
        "SELECT a.accepted_at_ms,a.real_level,e.payload FROM recurring_hunter_acceptances a "
        "JOIN character_achievement_events e ON (e.character_id,e.event_key)=(a.character_id,a.acceptance_event_key) "
        "WHERE a.character_id=%s AND a.account_id=%s AND a.definition_id=%s AND a.version=%s "
        "AND a.period_index=%s AND a.acceptance_event_key=%s AND a.completed_at_ms IS NULL "
        "AND a.expired_at_ms IS NULL",
        (character["id"], character["account_id"], DEFINITION, VERSION, period, key),
    ).fetchone()
    if (
        saved is None
        or saved["real_level"] < MINIMUM_LEVEL
        or not ANCHOR_MS + period * DAY_MS <= saved["accepted_at_ms"] <= now
        or saved["payload"]
        != receipt_fact(dict(character, level=saved["real_level"]), period)
    ):
        return None
    return {
        "period": period,
        "accepted_at_ms": saved["accepted_at_ms"],
        "receipt_key": key,
    }


def discovery_packet(store, character, actor_id, action_id):
    from wakfu_server import weekly_hunter_npc

    if (actor_id, action_id) != (
        weekly_hunter_npc.ACTOR,
        weekly_hunter_npc.ACTION,
    ) or character["level"] < MINIMUM_LEVEL:
        return None
    with store.connection() as db:
        return information(USAGE) if enabled(db) else None


def receive(db, store, character, *, accept):
    from wakfu_server import npc_placements, weekly_hunter_npc
    from wakfu_server.simple_item_actions import _idle

    from . import environmental_recurring_storage as recurring

    if not enabled(db):
        raise ValueError("The local pirate challenge is unavailable.")
    actor = db.execute(
        "SELECT * FROM world_native_npc_placements WHERE actor_id=%s AND enabled FOR SHARE",
        (weekly_hunter_npc.ACTOR,),
    ).fetchone()
    if actor is None:
        raise ValueError("Magnum is unavailable.")
    npc_placements.validate(actor)
    if (
        actor["reference_id"] != weekly_hunter_npc.REFERENCE
        or weekly_hunter_npc.ACTION not in actor["native_action_ids"]
        or not weekly_hunter_npc._nearby(character, actor)
    ):
        raise ValueError("Stand near Magnum to accept this local pirate challenge.")
    if character["level"] < MINIMUM_LEVEL:
        raise ValueError("The local pirate challenge requires level 51.")
    _, contract, _ = recurring._load(db, DEFINITION, VERSION)
    period = contract.period(recurring._now(db))
    if period is None:
        raise ValueError("The local pirate challenge has no current period.")
    previous = db.execute(
        "SELECT completed_at_ms FROM recurring_hunter_acceptances "
        "WHERE character_id=%s AND definition_id=%s AND period_index=%s",
        (character["id"], DEFINITION, period),
    ).fetchone()
    if previous is not None:
        return [
            information(
                "You have completed the local pirate challenge for today."
                if previous["completed_at_ms"] is not None
                else DIRECTIONS
            )
        ]
    if not accept:
        return [information(LABEL), information(USAGE)]
    _idle(db, character["id"], store.now())
    key = receipt_key(period)
    if not storage.record_event(
        db, character["id"], key, receipt_fact(character, period)
    ):
        raise ValueError(
            "The local pirate challenge already has its current acceptance."
        )
    result = recurring.accept_from_receipt(
        db, store, character, DEFINITION, receipt_key=key
    )
    return [*result["packets"], information(DIRECTIONS)]


def complete(
    db, store, character, row, fight, source_payload, original_actor_ids, *, operator
):
    """Settle only after the ordinary personal source's exact terminal validation."""
    from wakfu_server.achievements import mission_progress, source_quest_encounters
    from wakfu_server.achievements.service import drain_rewards

    from . import environmental_recurring_storage as recurring

    scope = current_scope(db, character)
    if scope is None or source_payload.get("pirate_acceptance") != scope:
        return []
    qualified = source_quest_encounters._eligible(db, store, character, row)
    if qualified is None:
        return []
    before, definition = qualified
    period = scope["period"]
    now_ms = recurring._now(db)
    if (now_ms - ANCHOR_MS) // DAY_MS != period:
        return []
    after, rewards, objectives, completed = mission_progress.advance_objective(
        before, definition, OBJECTIVE, character=character, store=store, now_ms=now_ms
    )
    if completed != [DEFINITION]:
        return []
    key = f"quest-source-victory:{BINDING}:{period}"
    if not storage.record_event(
        db,
        character["id"],
        key,
        dict(
            schema=source_quest_encounters.SCHEMA,
            kind="local_pirate_crew_victory",
            owner=character["id"],
            account_id=character["account_id"],
            fight_id=fight.id,
            group_key=source_payload["group_key"],
            original_actor_ids=sorted(original_actor_ids),
            source_sha256=source_payload["source_sha256"],
            acceptance=scope,
            operator=operator,
        ),
    ):
        raise ValueError("The local pirate challenge already has a terminal receipt.")
    for ref, _ in FORMATION:
        db.execute(
            "INSERT INTO recurring_hunter_victories(character_id,definition_id,period_index,version,"
            "fight_id,boss_reference,occurred_at_ms,source_event_key) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
            (character["id"], DEFINITION, period, VERSION, fight.id, ref, now_ms, key),
        )
    changed = db.execute(
        "UPDATE recurring_hunter_acceptances SET completed_at_ms=%s "
        "WHERE character_id=%s AND account_id=%s AND definition_id=%s AND period_index=%s "
        "AND version=%s AND completed_at_ms IS NULL AND expired_at_ms IS NULL RETURNING 1",
        (now_ms, character["id"], character["account_id"], DEFINITION, period, VERSION),
    ).fetchone()
    if changed is None:
        raise ValueError("The local pirate challenge lost its exact daily acceptance.")
    for identity, reward in rewards:
        storage.enqueue_reward(
            db,
            character["id"],
            identity,
            f"hunter-daily:{period}",
            str(reward["d"]),
            reward,
        )
    storage.store(db, character["id"], after)
    return [
        *wire.changes(character["id"], before, after, objectives, completed, now_ms),
        *drain_rewards(db, store, character),
    ]


def handle(app, text):
    from contextlib import nullcontext

    from wakfu_server.achievements import source_quest_encounters
    from wakfu_server.application import source_quest_encounter_dispatch
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.simple_item_actions import _idle

    state, runtime = app.state, app.runtime
    try:
        action = text.lower().split()[2:]
        if action not in ([], ["accept"], ["challenge"]):
            raise ValueError(USAGE)
        if (
            not state.loaded
            or state.character is None
            or app.environment_blocked()
            or app.environment_actor_is_hero()
            or state.environment_ticket is not None
        ):
            raise ValueError("Use this offer as the selected character outside combat.")
        challenge = action == ["challenge"]
        groups, store = runtime.COMBAT_GROUPS, runtime.STORE
        with runtime.POSITIONS.account_barrier(state.account_id):
            runtime.flush_positions(
                account_id=state.account_id,
                generation=state.generation,
                character_id=state.character["id"],
            )
            location = {**state.character, **state.position}
            with groups.lock if challenge else nullcontext(), store.connection() as db:
                _leased_owner(store, db, state.account_id, state.generation, location)
                character = store.character(state.account_id, location["id"], db)
                if character is None or any(
                    character[axis] != location[axis]
                    for axis in ("map_id", "instance_id", "x", "y", "z")
                ):
                    raise ValueError(
                        "Your position changed before the local pirate challenge."
                    )
                if challenge:
                    if (character["map_id"], character["instance_id"]) != (
                        MAP,
                        0,
                    ) or tuple(character[axis] for axis in "xyz") != POSITION:
                        raise ValueError(DIRECTIONS)
                    row = binding()
                    if (
                        row is None
                        or source_quest_encounters._eligible(db, store, character, row)
                        is None
                    ):
                        raise ValueError(
                            "Accept your current local pirate challenge from Magnum first."
                        )
                    _idle(db, character["id"], store.now())
                    result = source_quest_encounters._finish_action(
                        db, store, groups, character, row
                    )
                else:
                    packets = receive(db, store, character, accept=action == ["accept"])
            if challenge:
                source_quest_encounter_dispatch._apply(
                    app, dict(result, manual_attack=True)
                )
            else:
                app.publish_settled_quest_packets(packets)
    except (PositionOwnerBusy, DatabaseError, PoolTimeout):
        LOGGER.exception("Local pirate challenge deferred")
        runtime.send(
            state.connection,
            state.service,
            *information("The local pirate challenge is temporarily unavailable."),
        )
    except ValueError as error:
        runtime.send(state.connection, state.service, *information(str(error)))
