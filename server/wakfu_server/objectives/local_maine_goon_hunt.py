"""Explicit Wakemu offer for the archived Maine Goon daily."""

import logging

from psycopg import Error as DatabaseError
from psycopg_pool import PoolTimeout

from wakfu_server.achievements import lifecycle, storage
from wakfu_server.dungeon_runtime_config import canonical_hash, pinned_configuration
from wakfu_server.ecology_feedback import information
from wakfu_server.position_buffer import PositionOwnerBusy

POLICY = "wakemu.local-daily-hunter-maine-goon-v1"
SETTING = "local_maine_goon_hunt_v1"
SOURCE_KIND = "local_hunter_offer"
RECEIPT_KIND = "local_recurring_hunter_acceptance"
DEFINITION = 4143
VERSION = 1
OBJECTIVE = 8630
CATEGORY = 701
MINIMUM_LEVEL = 6
BOSS = 1816
DUNGEON = 1000312
ROUTE_KEY = "legacy-map-312-18736-713"
ROUTE_VERSION = 4
FINAL_ORDER = 3
ANCHOR_MS = 1475452800000
DAY_MS = 86400000
ARCHIVE_SHA256 = "bc01d62d7a877cdff1685eef556b8a3292ef4c9d98b739187e3edf87cf6df863"
CATALOG_REVISION = "60c21b0eca3134a403a3009432fdfc001d544d7ae51ea7a0ed49b2d2472fdcb6"
MONSTERS_SHA256 = "5480cb2cf3611cbbdd268c66e467f3404645dcdeb98a7b9fbb2cc620f018acc4"
PLAN_SHA256 = "2c2c983b130c86766aeaac40deb87b35f73b593b5185fabbcadcec2de53f7b9b"
REWARDS = ((7743, 6, None, 33890, False), (7744, 5, 12686, 20, False))
FORMATION = ((BOSS, "boss", 1), (2616, "monster", 1), (2617, "monster", 1))
USAGE = "Ask Magnum for this local daily with !localhunt maine-goon accept."
LOGGER = logging.getLogger(__name__)


def enabled(db):
    row = db.execute("SELECT value FROM settings WHERE name=%s", (SETTING,)).fetchone()
    return (
        row is not None
        and isinstance(row["value"], dict)
        and row["value"].get("enabled") is True
        and row["value"].get("policy") == POLICY
    )


def discovery_packet(store, character, actor_id, action_id):
    """Advertise the local offer after the normal Magnum interaction."""
    from wakfu_server import weekly_hunter_npc

    if (actor_id, action_id) != (
        weekly_hunter_npc.ACTOR,
        weekly_hunter_npc.ACTION,
    ) or character["level"] < MINIMUM_LEVEL:
        return None
    with store.connection() as db:
        if not enabled(db):
            return None
    return information("Ask Magnum about this local daily with !localhunt maine-goon.")


def load(db, contract, targets, rewards, *, attest):
    """Pin the archived rewards and the already active local terminal encounter."""
    from wakfu_server import dungeon_entry_paths

    archive = lifecycle._native(db, (DEFINITION,)).get(DEFINITION)
    if (
        archive is None
        or archive.get("aHe") != "False"
        or archive.get("cjI") != "False"
        or canonical_hash(archive) != ARCHIVE_SHA256
        or (
            contract["definition_id"],
            contract["version"],
            contract["objective_id"],
            contract["minimum_level"],
            contract["required_distinct"],
            contract["anchor_ms"],
            contract["period_ms"],
        )
        != (DEFINITION, VERSION, OBJECTIVE, MINIMUM_LEVEL, 1, ANCHOR_MS, DAY_MS)
        or tuple(row["boss_reference"] for row in targets) != (BOSS,)
        or tuple(
            tuple(
                row[key]
                for key in (
                    "reward_id",
                    "native_type",
                    "reference",
                    "amount",
                    "native_flag",
                )
            )
            for row in rewards
        )
        != REWARDS
    ):
        raise ValueError("The local Maine Goon offer differs from its archived source")
    configuration = pinned_configuration(db, ROUTE_KEY, ROUTE_VERSION)
    rooms = dungeon_entry_paths.frozen_rooms(configuration)
    last = max(rooms, key=lambda room: room["order"], default=None)
    if (
        last is None
        or last["order"] != FINAL_ORDER
        or tuple((row["ref_id"], row["role"], row["count"]) for row in last["monsters"])
        != FORMATION
    ):
        raise ValueError("The local Maine Goon terminal encounter changed")
    attest(
        CATALOG_REVISION,
        "monsters.json",
        MONSTERS_SHA256,
        BOSS,
        ROUTE_KEY,
        ROUTE_VERSION,
        PLAN_SHA256,
        DUNGEON,
        FINAL_ORDER,
    )
    return {
        "native_catalog_revision": CATALOG_REVISION,
        "monsters_path": "monsters.json",
        "native_reward_order": tuple(reward[0] for reward in REWARDS),
        "category_id": CATEGORY,
        "dungeon_definition_id": DUNGEON,
        "route_key": ROUTE_KEY,
        "route_policy_version": ROUTE_VERSION,
        "catalog_hash": configuration["compiled_plan"]["document_sha256"],
        "final_room_order": FINAL_ORDER,
        "frozen_rooms": rooms,
        "final_roster": tuple(reference for reference, _, _ in FORMATION),
        "boss_references": (BOSS,),
    }


def receipt_key(period):
    return f"local-hunter:maine-goon:{period}:accept"


def receipt_fact(character, period):
    from wakfu_server import weekly_hunter_npc

    return {
        "kind": RECEIPT_KIND,
        "source_kind": SOURCE_KIND,
        "policy": POLICY,
        "definition_id": DEFINITION,
        "version": VERSION,
        "period_index": period,
        "real_level": character["level"],
        "character_id": character["id"],
        "account_id": character["account_id"],
        "actor_id": weekly_hunter_npc.ACTOR,
        "source_reference": weekly_hunter_npc.REFERENCE,
        "action_id": weekly_hunter_npc.ACTION,
    }


def validate_acceptance(db, character, contract, fact, *, key, accepted_at):
    """Accept only the exact local receipt minted for this locked owner and day."""
    period = contract.period(accepted_at)
    if (
        period is None
        or not enabled(db)
        or key != receipt_key(period)
        or fact != receipt_fact(character, period)
    ):
        raise ValueError("Missing the authenticated local Maine Goon offer receipt")


def _receive(db, store, character, *, accept):
    from wakfu_server import npc_placements, weekly_hunter_npc

    from . import environmental_recurring_storage as recurring

    if not enabled(db):
        raise ValueError("The local Maine Goon daily is unavailable.")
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
        raise ValueError("Stand near Magnum to view the local hunt.")
    if character["level"] < MINIMUM_LEVEL:
        raise ValueError("The local Maine Goon daily requires level 6.")
    source, contract, _ = recurring._load(db, DEFINITION, VERSION)
    if source["interpretation_policy"] != POLICY:
        raise ValueError("Unexpected local Maine Goon contract")
    period = contract.period(recurring._now(db))
    if period is None:
        raise ValueError("The local Maine Goon daily has no current period.")
    previous = db.execute(
        "SELECT completed_at_ms FROM recurring_hunter_acceptances "
        "WHERE character_id=%s AND definition_id=%s AND period_index=%s",
        (character["id"], DEFINITION, period),
    ).fetchone()
    if previous is not None:
        text = (
            "You have completed this hunt for today."
            if previous["completed_at_ms"] is not None
            else "Defeat Maine Goon in the final room of Grandmeow's House."
        )
        return (information(text),)
    if not accept:
        return (
            information("Local daily: defeat Maine Goon in Grandmeow's House."),
            information(USAGE),
        )
    from wakfu_server.items.simple_item_actions import _idle

    _idle(db, character["id"], store.now())
    key = receipt_key(period)
    if not storage.record_event(
        db, character["id"], key, receipt_fact(character, period)
    ):
        raise ValueError("The local hunt already has an acceptance receipt.")
    result = recurring.accept_from_receipt(
        db, store, character, DEFINITION, receipt_key=key
    )
    return (
        *result["packets"],
        information(
            "Hunt accepted. Defeat Maine Goon in the final room of Grandmeow's House."
        ),
    )


def handle(app, text):
    """Handle a normal player command beside Magnum after flushing movement."""
    state, runtime = app.state, app.runtime
    parts = text.lower().split()
    if parts not in (
        ["!localhunt", "maine-goon"],
        ["!localhunt", "maine-goon", "accept"],
    ):
        runtime.send(state.connection, state.service, *information(USAGE))
        return
    try:
        if (
            not state.loaded
            or state.character is None
            or app.environment_blocked()
            or app.environment_actor_is_hero()
            or state.environment_ticket is not None
        ):
            raise ValueError("Use this offer as the selected character outside combat.")
        account, actor = state.account_id, state.character["id"]
        with runtime.POSITIONS.account_barrier(account):
            runtime.flush_positions(
                account_id=account, generation=state.generation, character_id=actor
            )
            store = runtime.STORE
            with store.connection() as db:
                db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account,))
                store.lock_character(
                    db, account, state.generation, actor, selected=True
                )
                character = store.character(account, actor, db)
                packets = _receive(db, store, character, accept=len(parts) == 3)
    except (PositionOwnerBusy, DatabaseError, PoolTimeout):
        LOGGER.exception("Local Maine Goon offer deferred")
        packets = (information("The local hunt is temporarily unavailable."),)
    except ValueError as error:
        packets = (information(str(error)),)
    for packet in packets:
        runtime.send(state.connection, state.service, *packet)
