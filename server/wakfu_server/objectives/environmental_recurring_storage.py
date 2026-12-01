"""Owned recurring hunter acceptance, durable victories and native rewards.

All operations share the caller's transaction. Source contracts never activate
quests: acceptance requires a stored event from a qualified offer.
Original story, Almanax and guild daily quests are outside this module.
"""

from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
import struct

from wakfu_server.achievements import lifecycle, storage, wire
from wakfu_server.achievements.service import _owner, drain_rewards
from wakfu_server.hunter_rotation import DAY_MS, effective_ms
from . import environmental_daily_boss_groups, moon_weekly_prerequisite
from .environmental_recurring_contracts import (
    HunterContract,
    NativeReward,
    accept_hunter,
)

DAILY_POLICY = "wakemu.daily-hunter-public-final-room-v1"
DAILY_NATIVE_POLICY = "wakemu.daily-hunter-native-objective-final-room-v1"
DAILY_GROUP_POLICY = environmental_daily_boss_groups.POLICY
DAILY_GROUP_POLICIES = environmental_daily_boss_groups.POLICIES
ROTATING_DAILY_POLICIES = (DAILY_POLICY, DAILY_NATIVE_POLICY, *DAILY_GROUP_POLICIES)
MODULOX_POLICY = "wakemu.modulox-native-adjusted-final-room-v1"
_PERIOD_CLOCK = "CASE WHEN c.interpretation_policy=ANY(%s) THEN %s ELSE %s END"


@lru_cache(maxsize=256)
def _daily_source(
    revision,
    path,
    source_sha,
    boss,
    route,
    version,
    plan_sha,
    dungeon,
    final_order,
    *,
    native_property_id=None,
    native_family_id=None,
    target_occurrences=(),
):
    """Attest immutable published records without loading a monster catalog."""
    from wakfu_server import native_catalog
    from wakfu_server.paths import DATA_ROOT
    from wakfu_server.dungeon_runtime_config import canonical_hash

    from wakfu_server.native_catalog_compatibility import require_source_revision

    require_source_revision(revision, (path,))
    monster = native_catalog.record(DATA_ROOT / path, "monsters", boss)
    document_sha = native_catalog.document_hashes().get(path)
    with native_catalog._database().connection() as db:
        configuration = db.execute(
            "SELECT configuration FROM dungeon_runtime_configurations "
            "WHERE route_key=%s AND policy_version=%s",
            (route, version),
        ).fetchone()
    if (
        monster is None
        or monster.get("ref") != boss
        or document_sha != source_sha
        or configuration is None
    ):
        raise ValueError("Daily hunter original target source is unavailable")
    plan = configuration["configuration"]["compiled_plan"]
    rooms = plan["rooms"]
    final = max(rooms, key=lambda row: row["order"]) if rooms else None
    if (
        canonical_hash(plan) != plan_sha
        or plan["definition_id"] != dungeon
        or final is None
        or final["order"] != final_order
    ):
        raise ValueError("Daily hunter final-room authority changed")
    if native_property_id is None and native_family_id is None:
        if target_occurrences or {
            row["ref_id"] for row in final["monsters"] if row["role"] == "boss"
        } != {boss}:
            raise ValueError("Daily hunter final-room boss authority changed")
    else:
        actual = tuple(
            (index, row["role"], row["count"])
            for index, row in enumerate(final["monsters"])
            if row["ref_id"] == boss
        )
        properties = monster.get("raw_visual_arrays", {}).get("csc", [])
        if native_family_id is None:
            qualified = type(native_property_id) is int and native_property_id == 43
            if not isinstance(properties, (list, tuple)) or 43 not in properties:
                qualified = False
        else:
            qualified = (
                native_property_id is None
                and type(native_family_id) is int
                and native_family_id > 0
                and monster.get("family_id") == native_family_id
                and isinstance(properties, (list, tuple))
                and 43 not in properties
                and all(role == "monster" for _, role, _ in actual)
            )
        if not qualified or not target_occurrences or actual != target_occurrences:
            raise ValueError(
                "Daily hunter native property, family or target occurrences changed"
            )
    return True


def _milliseconds(value):
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise ValueError("Recurring receipt requires an authoritative timestamp")
    delta = value - datetime(1970, 1, 1, tzinfo=timezone.utc)
    return delta.days * 86400000 + delta.seconds * 1000 + delta.microseconds // 1000


def _now(db):
    return db.execute(
        "SELECT floor(EXTRACT(EPOCH FROM CURRENT_TIMESTAMP)*1000)::bigint AS now_ms"
    ).fetchone()["now_ms"]


def _positive(value, name):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError("Invalid recurring " + name)
    return value


def _load(db, definition_id, version=None):
    _positive(definition_id, "definition")
    if version is None:
        row = db.execute(
            "SELECT * FROM recurring_hunter_contracts WHERE definition_id=%s "
            "ORDER BY version DESC LIMIT 1",
            (definition_id,),
        ).fetchone()
    else:
        row = db.execute(
            "SELECT * FROM recurring_hunter_contracts WHERE definition_id=%s AND version=%s",
            (definition_id, version),
        ).fetchone()
    if row is None:
        raise ValueError("Missing qualified recurring hunter contract")
    key = (row["definition_id"], row["version"])
    targets = db.execute(
        "SELECT * FROM recurring_hunter_targets WHERE definition_id=%s AND version=%s "
        "ORDER BY boss_reference",
        key,
    ).fetchall()
    rewards = db.execute(
        "SELECT * FROM recurring_hunter_rewards WHERE definition_id=%s AND version=%s "
        "ORDER BY reward_id",
        key,
    ).fetchall()
    if (
        len(targets) < row["required_distinct"]
        or not rewards
        or type(row["period_ms"]) is not int
        or row["period_ms"] not in (86400000, 604800000)
        or row["cooldown_ms"] != 0
    ):
        raise ValueError("Incomplete immutable recurring hunter contract")
    if row["period_ms"] == 86400000:
        from . import local_maine_goon_hunt, local_pirate_crew

        if row["interpretation_policy"] == local_maine_goon_hunt.POLICY:
            authority = local_maine_goon_hunt.load(
                db, row, targets, rewards, attest=_daily_source
            )
        elif row["interpretation_policy"] == local_pirate_crew.POLICY:
            authority = local_pirate_crew.load(db, row, targets, rewards)
        elif row["interpretation_policy"] == MODULOX_POLICY:
            from .environmental_modulox_contracts import load

            authority = load(db, row, targets, rewards, attest=_daily_source)
        elif row["interpretation_policy"] == DAILY_NATIVE_POLICY:
            from .environmental_modulox_contracts import attest_authority

            authority = db.execute(
                "SELECT * FROM recurring_hunter_native_target_authority "
                "WHERE definition_id=%s AND version=%s",
                key,
            ).fetchone()
            if (
                authority is None
                or authority["interpretation_policy"] != DAILY_NATIVE_POLICY
                or authority["reward_policy"] != "fixed-native-parameter-no-booster"
                or authority["minimum_level_authority"]
                != "wakemu-reconstruction:original-native-category-bracket-minimum"
                or authority["minimum_level"] != row["minimum_level"]
                or len(targets) != 1
                or authority["boss_reference"] != targets[0]["boss_reference"]
                or row["required_distinct"] != 1
                or len(rewards) != 2
                or {r["native_type"] for r in rewards} != {5, 6}
                or len(authority["native_reward_order"]) != 2
                or len(set(authority["native_reward_order"])) != 2
                or set(authority["native_reward_order"])
                != {r["reward_id"] for r in rewards}
            ):
                raise ValueError(
                    "Daily hunter lacks its exact original native objective authority"
                )
            attest_authority(db, authority, attest=_daily_source, kind="daily")
        elif row["interpretation_policy"] in DAILY_GROUP_POLICIES:
            authority = environmental_daily_boss_groups.load(
                db, row, targets, rewards, attest=_daily_source
            )
        else:
            authority = db.execute(
                "SELECT * FROM recurring_hunter_target_authority "
                "WHERE definition_id=%s AND version=%s",
                key,
            ).fetchone()
            if (
                authority is None
                or len(targets) != 1
                or row["required_distinct"] != 1
                or row["interpretation_policy"] != DAILY_POLICY
                or authority["interpretation_policy"] != DAILY_POLICY
                or authority["reward_policy"] != "fixed-native-parameter-no-booster"
                or authority["minimum_level"] != row["minimum_level"]
                or authority["boss_reference"] != targets[0]["boss_reference"]
                or len(rewards) != 2
                or set(authority["native_reward_order"])
                != {r["reward_id"] for r in rewards}
            ):
                raise ValueError(
                    "Daily hunter lacks its source-derived target authority"
                )
        from wakfu_server import native_catalog

        # This mutable publication check must run even when the immutable
        # record/configuration attestation below is already cached.
        from wakfu_server.native_catalog_compatibility import require_source_revision

        if row["interpretation_policy"] != local_pirate_crew.POLICY:
            require_source_revision(
                authority["native_catalog_revision"], (authority["monsters_path"],)
            )
        if row["interpretation_policy"] == DAILY_POLICY:
            _daily_source(
                authority["native_catalog_revision"],
                authority["monsters_path"],
                authority["monsters_sha256"],
                authority["boss_reference"],
                authority["route_key"],
                authority["route_policy_version"],
                authority["plan_sha256"],
                authority["dungeon_definition_id"],
                authority["final_room_order"],
            )
        row = dict(row, daily_target_authority=dict(authority))
        by_id = {r["reward_id"]: r for r in rewards}
        rewards = [by_id[identity] for identity in authority["native_reward_order"]]
    contract = HunterContract(
        row["definition_id"],
        row["objective_id"],
        row["minimum_level"],
        tuple(t["boss_reference"] for t in targets),
        tuple(t["variable_name"] for t in targets),
        row["required_distinct"],
        row["anchor_ms"],
        row["period_ms"],
        row["cooldown_ms"],
        tuple(
            NativeReward(
                {5: "item", 6: "player_xp", 17: "player_xp_per_mob_xp"}[
                    r["native_type"]
                ],
                r["reference"],
                r["amount"],
                r["native_flag"],
            )
            for r in rewards
        ),
        row["interpretation_policy"],
    )
    return row, contract, rewards


def _remove_current(state, identity, objective_id):
    _positive(identity, "definition")
    _positive(objective_id, "objective")
    lifecycle.reset(state, identity)
    for key in ("running", "completed", "tracking"):
        state[key] = [i for i in state[key] if i != identity]
    state["objectives"] = [i for i in state["objectives"] if i != objective_id]
    state["completion_dates"].pop(str(identity), None)
    if identity == moon_weekly_prerequisite.WEEKLY:
        moon_weekly_prerequisite.project_progress(state)


def synchronize(db, store, character):
    """Reset only this family's expired journal projections; keep all receipts."""
    _owner(db, character)
    now_ms = _now(db)
    rotation_ms = effective_ms(db, now_ms)
    rows = db.execute(
        "SELECT a.*,c.objective_id AS expired_objective_id FROM recurring_hunter_acceptances a JOIN recurring_hunter_contracts c "
        "USING(definition_id,version) WHERE a.character_id=%s AND a.expired_at_ms IS NULL "
        f"AND c.anchor_ms+(a.period_index+1)*c.period_ms<={_PERIOD_CLOCK} FOR UPDATE OF a",
        (character["id"], list(ROTATING_DAILY_POLICIES), rotation_ms, now_ms),
    ).fetchall()
    if not rows:
        return []
    before = storage.load_locked(db, character["id"])
    after = deepcopy(before)
    resets = []
    for row in rows:
        # Expiration relies on the immutable accepted contract's identifiers,
        # not on the availability of its combat catalog or reward publisher.
        _remove_current(after, row["definition_id"], row["expired_objective_id"])
        resets.append(
            (13205, struct.pack(">qi", character["id"], row["definition_id"]))
        )
        db.execute(
            "UPDATE recurring_hunter_acceptances SET expired_at_ms=%s WHERE character_id=%s "
            "AND definition_id=%s AND period_index=%s",
            (now_ms, character["id"], row["definition_id"], row["period_index"]),
        )
    if after != before:
        storage.store(db, character["id"], after)
    return resets + wire.changes(character["id"], before, after, [], [], now_ms)


def synchronize_owned(
    store,
    account_id,
    generation,
    character_id,
    *,
    next_boundary_ms=None,
    now_ms=None,
    include_company=False,
):
    """Reconcile expired cycles on session entry and at native period boundaries.

    The boundary is connection-local; the database remains authoritative for
    both expiration and the next scheduled checkpoint. Check all published
    contracts so accepting a new mission does not require changing the cache.
    """
    import time

    wall_ms = time.time_ns() // 1_000_000 if now_ms is None else now_ms
    if type(wall_ms) is not int or wall_ms < 0:
        raise ValueError("Invalid recurring hunter checkpoint clock")
    if next_boundary_ms is not None:
        if type(next_boundary_ms) is not int or next_boundary_ms < 0:
            raise ValueError("Invalid recurring hunter checkpoint boundary")
        if wall_ms < next_boundary_ms:
            return next_boundary_ms, []
    with store.connection() as db:
        # Match the account-before-character order used by achievement writes.
        db.execute("SELECT id FROM accounts WHERE id=%s FOR UPDATE", (account_id,))
        store.lock_character(db, account_id, generation, character_id)
        db_now = _now(db)
        character_ids = [character_id]
        if include_company:
            rows = db.execute(
                "SELECT s.character_id FROM account_hero_slots s "
                "JOIN account_hero_rosters r ON r.account_id=s.account_id "
                "JOIN characters c ON c.id=s.character_id AND c.account_id=s.account_id "
                "WHERE r.account_id=%s AND r.leader_id=%s AND c.deleted_at IS NULL "
                "ORDER BY s.slot",
                (account_id, character_id),
            ).fetchall()
            character_ids.extend(row["character_id"] for row in rows)
        packets = []
        for owner_id in character_ids:
            packets.extend(
                synchronize(db, store, {"id": owner_id, "account_id": account_id})
            )
        rows = db.execute(
            "SELECT DISTINCT anchor_ms,period_ms FROM recurring_hunter_contracts"
        ).fetchall()
        boundaries = [
            row["anchor_ms"]
            + ((db_now - row["anchor_ms"]) // row["period_ms"] + 1) * row["period_ms"]
            for row in rows
            if type(row["anchor_ms"]) is int
            and type(row["period_ms"]) is int
            and row["period_ms"] > 0
            and row["anchor_ms"] <= db_now
        ]
        # Periodically discover newly published contracts without a query on
        # every idle iteration. Existing cycle boundaries are never deferred.
        return min([db_now + 3_600_000, *boundaries]), packets


def accept_from_receipt(db, store, character, definition_id, *, receipt_key):
    """Consume an actual server acceptance after its offer is validated.

    There is deliberately no client packet decoder or automatic acceptance. The
    original producer writes the achievement event in this same transaction and
    its exact source must have a separately recovered immutable source binding.
    """
    _owner(db, character)
    if type(receipt_key) is not str or not 1 <= len(receipt_key) <= 200:
        raise ValueError("Missing native recurring acceptance receipt")
    _positive(definition_id, "definition")
    receipt = db.execute(
        "SELECT payload,created_at FROM character_achievement_events "
        "WHERE character_id=%s AND event_key=%s",
        (character["id"], receipt_key),
    ).fetchone()
    if receipt is None:
        raise ValueError("Missing durable owned native acceptance")
    fact = receipt["payload"]
    from . import local_maine_goon_hunt, local_pirate_crew

    local_offers = (local_maine_goon_hunt, local_pirate_crew)
    local_fact = (
        type(fact) is dict and fact.get("kind") == local_maine_goon_hunt.RECEIPT_KIND
    )
    local_offer = (
        next(
            (offer for offer in local_offers if offer.DEFINITION == definition_id), None
        )
        if local_fact
        else None
    )
    if (
        type(fact) is not dict
        or fact.get("definition_id") != definition_id
        or type(fact.get("definition_id")) is not int
        or (
            not local_offer
            and (
                fact.get("kind") != "native_recurring_acceptance"
                or fact.get("source_kind") not in ("npc_dialogue", "native_share")
            )
        )
        or (local_fact and local_offer is None)
    ):
        raise ValueError("Unqualified original recurring acceptance event")
    accepted_at = _milliseconds(receipt["created_at"])
    now_ms = _now(db)
    rotation_ms = effective_ms(db, now_ms)
    selection_day = fact.get("selected_utc_day", accepted_at // DAY_MS)
    if (
        type(selection_day) is not int
        or not 0 <= selection_day <= (2**63 - 1) // DAY_MS
    ):
        raise ValueError("Invalid selected daily hunter day")
    replay = db.execute(
        "SELECT definition_id,version,period_index FROM recurring_hunter_acceptances "
        "WHERE character_id=%s AND acceptance_event_key=%s",
        (character["id"], receipt_key),
    ).fetchone()
    if replay is not None and replay["definition_id"] != definition_id:
        raise ValueError("Recurring acceptance identity changed")
    choices = []
    if not local_offer:
        choices = db.execute(
            "SELECT version FROM recurring_hunter_daily_choices "
            "WHERE definition_id=%s AND utc_day=%s",
            (definition_id, selection_day),
        ).fetchall()
        if len(choices) > 1:
            raise ValueError("Ambiguous daily hunter selected source version")
    # A newer published contract cannot replace today's issued offer or the
    # immutable version already consumed by this owner's acceptance receipt.
    if replay is not None:
        pinned_version = replay["version"]
    elif local_offer:
        pinned_version = local_offer.VERSION
    else:
        pinned_version = choices[0]["version"] if choices else None
    row, contract, _ = _load(db, definition_id, pinned_version)
    local_policy = next(
        (
            offer
            for offer in local_offers
            if offer.POLICY == row["interpretation_policy"]
        ),
        None,
    )
    if local_offer is not local_policy:
        raise ValueError("Recurring hunter receipt differs from its offer policy")
    if not local_offer:
        reference = _positive(fact.get("source_reference"), "acceptance source")
        action_id = _positive(fact.get("action_id"), "acceptance action")
        qualified = db.execute(
            "SELECT 1 FROM recurring_hunter_acceptance_sources WHERE definition_id=%s AND version=%s "
            "AND source_kind=%s AND source_reference=%s AND action_id=%s",
            (definition_id, row["version"], fact["source_kind"], reference, action_id),
        ).fetchone()
        if qualified is None:
            raise ValueError(
                "Original hunter acceptance producer has not been recovered"
            )
    owner = db.execute(
        "SELECT level FROM characters WHERE id=%s AND account_id=%s",
        (character["id"], character["account_id"]),
    ).fetchone()
    rotating = row["interpretation_policy"] in ROTATING_DAILY_POLICIES
    accepted_clock = (
        max(accepted_at, selection_day * DAY_MS) if rotating else accepted_at
    )
    current_clock = rotation_ms if rotating else now_ms
    if accepted_at > now_ms or contract.period(accepted_clock) != contract.period(
        current_clock
    ):
        raise ValueError("Acceptance requires its current owned native period")
    if local_offer:
        local_offer.validate_acceptance(
            db,
            dict(character, level=owner["level"]),
            contract,
            fact,
            key=receipt_key,
            accepted_at=accepted_at,
        )
    elif contract.period_ms == 86400000:
        from .environmental_daily_selection import chosen_for_receipt

        choice = chosen_for_receipt(
            db,
            category_id=row["daily_target_authority"]["category_id"],
            occurred_at_ms=accepted_clock,
            definition_id=definition_id,
            version=row["version"],
        )
        if choice is None:
            raise ValueError("Daily hunter is not the selected server-wide offer")
    if replay is not None:
        if (
            replay["definition_id"] != definition_id
            or replay["version"] != row["version"]
        ):
            raise ValueError("Recurring acceptance identity changed")
        return dict(
            applied=False,
            definition_id=definition_id,
            period=replay["period_index"],
            packets=synchronize(db, store, character),
        )
    if (
        fact.get("real_level") != owner["level"]
        or type(fact.get("real_level")) is not int
    ):
        raise ValueError("Acceptance requires its authoritative real level")
    progress = accept_hunter(
        contract,
        character_id=character["id"],
        real_level=owner["level"],
        at_ms=accepted_clock,
        acceptance_receipt_key=receipt_key,
    )
    period = progress.acceptance.period
    packets = synchronize(db, store, character)
    prior = db.execute(
        "SELECT * FROM recurring_hunter_acceptances WHERE character_id=%s AND definition_id=%s "
        "AND period_index=%s FOR UPDATE",
        (character["id"], definition_id, period),
    ).fetchone()
    if prior is not None:
        return dict(
            applied=False, definition_id=definition_id, period=period, packets=packets
        )
    if row["interpretation_policy"] == MODULOX_POLICY:
        from .environmental_modulox_contracts import accept_category

        if not accept_category(
            db, character, row["daily_target_authority"], now_ms=now_ms
        ):
            raise ValueError("Modulox category has an active or non-resettable quest")
    before = storage.load_locked(db, character["id"])
    if definition_id in before["running"] or definition_id in before["completed"]:
        raise ValueError(
            "Existing journal state lacks this recurring acceptance authority"
        )
    db.execute(
        "INSERT INTO recurring_hunter_acceptances(character_id,definition_id,version,period_index,"
        "account_id,accepted_at_ms,real_level,acceptance_event_key) VALUES(%s,%s,%s,%s,%s,%s,%s,%s)",
        (
            character["id"],
            definition_id,
            row["version"],
            period,
            character["account_id"],
            accepted_at,
            owner["level"],
            receipt_key,
        ),
    )
    after = deepcopy(before)
    after["running"] = sorted(set(after["running"]) | {definition_id})
    from wakfu_server.achievements.mission_progress import auto_track

    auto_track(after, definition_id)
    definitions = None
    if definition_id == moon_weekly_prerequisite.WEEKLY:
        moon_weekly_prerequisite.project_progress(after)
        definitions = lifecycle._native(db, [definition_id])
    storage.store(db, character["id"], after)
    packets += wire.changes(
        character["id"], before, after, [], [], accepted_at, definitions=definitions
    )
    return dict(
        applied=True, definition_id=definition_id, period=period, packets=packets
    )


def activation_dates(db, character_id):
    """Native journal bootstrap dates for current actually accepted periods."""
    now_ms = _now(db)
    rotation_ms = effective_ms(db, now_ms)
    rows = db.execute(
        "SELECT a.definition_id,a.accepted_at_ms FROM recurring_hunter_acceptances a "
        "JOIN recurring_hunter_contracts c USING(definition_id,version) "
        f"CROSS JOIN LATERAL (SELECT {_PERIOD_CLOCK} AS now_ms) period_clock "
        "WHERE a.character_id=%s AND a.expired_at_ms IS NULL "
        "AND c.anchor_ms+a.period_index*c.period_ms<=period_clock.now_ms "
        "AND c.anchor_ms+(a.period_index+1)*c.period_ms>period_clock.now_ms",
        (list(ROTATING_DAILY_POLICIES), rotation_ms, now_ms, character_id),
    ).fetchall()
    return {r["definition_id"]: r["accepted_at_ms"] for r in rows}


def settle_combat(db, store, character, fight, event):
    """Reuse the original winning final-room achievement receipt, never a kill request."""
    _owner(db, character)
    admitted = db.execute(
        "SELECT 1 FROM recurring_hunter_acceptances WHERE character_id=%s "
        "AND expired_at_ms IS NULL LIMIT 1",
        (character["id"],),
    ).fetchone()
    if admitted is None:
        return dict(packets=[], completed=[], credited=[])
    receipt = db.execute(
        "SELECT payload,created_at FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
        (character["id"], "fight:" + str(fight.id)),
    ).fetchone()
    if receipt is None or receipt["payload"] != event:
        raise ValueError(
            "Recurring hunter requires its actual achievement settlement receipt"
        )
    from wakfu_server.achievements.service import _event

    # Revalidate durable participant, original dead roster and completed dungeon.
    original = [
        {"id": identity, "ref": reference}
        for identity, reference in event["original_monsters"]
    ]
    if _event(db, character, fight, original) != event:
        raise ValueError("Recurring hunter settlement source changed")
    packets = synchronize(db, store, character)
    if event["completed_dungeon_id"] is None:
        return dict(packets=packets, completed=[], credited=[])
    run = db.execute(
        "SELECT r.rooms,r.catalog_hash,r.branch_key,e.room_order,i.context_route_key,"
        "i.context_policy_version,i.definition_id FROM dungeon_room_encounters e "
        "JOIN dungeon_room_runs r ON r.instance_id=e.instance_id "
        "JOIN dungeon_instances i ON i.instance_id=e.instance_id "
        "WHERE e.fight_id=%s AND e.status='victory' AND r.status='completed'",
        (fight.id,),
    ).fetchone()
    if run is None:
        return dict(packets=packets, completed=[], credited=[])
    room = next((r for r in run["rooms"] if r["order"] == run["room_order"]), None)
    bosses = (
        set()
        if room is None
        else {r["ref_id"] for r in room["monsters"] if r["role"] == "boss"}
    )
    defeated = bosses & {reference for _, reference in event["original_monsters"]}
    occurred = _milliseconds(receipt["created_at"])
    now_ms = _now(db)
    rotation_ms = effective_ms(db, now_ms)
    rows = db.execute(
        "SELECT * FROM recurring_hunter_acceptances WHERE character_id=%s "
        "AND expired_at_ms IS NULL AND completed_at_ms IS NULL FOR UPDATE",
        (character["id"],),
    ).fetchall()
    before = storage.load_locked(db, character["id"])
    after = deepcopy(before)
    completed, objectives, credited = [], [], []
    from . import local_maine_goon_hunt, local_pirate_crew

    for accepted in rows:
        identity, period = accepted["definition_id"], accepted["period_index"]
        source, contract, rewards = _load(db, identity, accepted["version"])
        if source["interpretation_policy"] == local_pirate_crew.POLICY:
            # Its independent personal source settles only its own exact fight.
            continue
        rotating = source["interpretation_policy"] in ROTATING_DAILY_POLICIES
        occurred_clock = rotation_ms if rotating and rotation_ms > now_ms else occurred
        current_clock = rotation_ms if rotating else now_ms
        if (
            occurred < accepted["accepted_at_ms"]
            or contract.period(occurred_clock) != period
            or contract.period(current_clock) != period
        ):
            continue
        if identity not in before["running"]:
            raise ValueError("Accepted recurring hunter lacks its journal state")
        if (
            contract.period_ms == 86400000
            and event["completed_dungeon_id"]
            != source["daily_target_authority"]["dungeon_definition_id"]
        ):
            continue
        contract_defeated = defeated
        if identity == moon_weekly_prerequisite.WEEKLY:
            contract_defeated = moon_weekly_prerequisite.route_targets(
                db, event["completed_dungeon_id"], defeated, fight_id=fight.id
            )
        if source["interpretation_policy"] in (MODULOX_POLICY, DAILY_NATIVE_POLICY):
            from .environmental_modulox_contracts import native_boss_targets

            native_kind = (
                "daily"
                if source["interpretation_policy"] == DAILY_NATIVE_POLICY
                else "modulox"
            )
            native_targets = native_boss_targets(
                db,
                fight,
                event,
                source["daily_target_authority"],
                room,
                room_order=run["room_order"],
                kind=native_kind,
                daily_run=run if native_kind == "daily" else None,
            )
            if native_targets is not None:
                contract_defeated = native_targets
        if source["interpretation_policy"] == MODULOX_POLICY:
            from .environmental_modulox_contracts import victory

            if not contract_defeated.intersection(contract.boss_references):
                continue
            if not victory(db, character, fight, source["daily_target_authority"]):
                continue
        local_offer = source["interpretation_policy"] == local_maine_goon_hunt.POLICY
        if local_offer and run["branch_key"] is not None:
            continue
        group_daily = (
            local_offer or source["interpretation_policy"] in DAILY_GROUP_POLICIES
        )
        if group_daily:
            contract_defeated = environmental_daily_boss_groups.winning_targets(
                fight.id, event, source["daily_target_authority"], run
            )
            if not contract_defeated:
                continue
        for boss in sorted(contract_defeated & set(contract.boss_references)):
            inserted = db.execute(
                "INSERT INTO recurring_hunter_victories(character_id,definition_id,period_index,version,"
                "fight_id,boss_reference,occurred_at_ms,source_event_key) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT DO NOTHING RETURNING boss_reference",
                (
                    character["id"],
                    identity,
                    period,
                    accepted["version"],
                    fight.id,
                    boss,
                    occurred,
                    "fight:" + str(fight.id),
                ),
            ).fetchone()
            if inserted is not None:
                credited.append(
                    dict(definition_id=identity, boss_reference=boss, fight_id=fight.id)
                )
        if identity == moon_weekly_prerequisite.WEEKLY:
            bosses = moon_weekly_prerequisite.active_bosses(db, character["id"], period)
            count = moon_weekly_prerequisite.project_progress(after, bosses)
        elif group_daily:
            count = db.execute(
                "SELECT COUNT(DISTINCT boss_reference)::integer AS total FROM recurring_hunter_victories "
                "WHERE character_id=%s AND definition_id=%s AND period_index=%s AND fight_id=%s",
                (character["id"], identity, period, fight.id),
            ).fetchone()["total"]
        else:
            count = db.execute(
                "SELECT COUNT(DISTINCT boss_reference)::integer AS total FROM recurring_hunter_victories "
                "WHERE character_id=%s AND definition_id=%s AND period_index=%s",
                (character["id"], identity, period),
            ).fetchone()["total"]
        if count < contract.required_distinct:
            continue
        db.execute(
            "UPDATE recurring_hunter_acceptances SET completed_at_ms=%s WHERE character_id=%s "
            "AND definition_id=%s AND period_index=%s",
            (occurred, character["id"], identity, period),
        )
        after["running"] = [i for i in after["running"] if i != identity]
        after["completed"] = sorted(set(after["completed"]) | {identity})
        after["objectives"] = sorted(set(after["objectives"]) | {contract.objective_id})
        after["completion_dates"][str(identity)] = occurred
        after["recent"].append(dict(id=identity, date_ms=occurred))
        completed.append(identity)
        objectives.append(contract.objective_id)
        for reward in rewards:
            payload = dict(
                d=reward["reward_id"],
                aeV=reward["native_type"],
                ckk=reward["native_flag"],
                ckl=(
                    [reward["reference"], reward["amount"]]
                    if reward["native_type"] == 5
                    else [reward["amount"]]
                ),
            )
            prefix = (
                "modulox-daily:"
                if source["interpretation_policy"] == MODULOX_POLICY
                else (
                    "hunter-daily:"
                    if contract.period_ms == 86400000
                    else "hunter-weekly:"
                )
            )
            cycle = prefix + str(period)
            storage.enqueue_reward(
                db, character["id"], identity, cycle, str(reward["reward_id"]), payload
            )
    if completed:
        after["recent"] = after["recent"][-255:]
        after["tracking"] = [i for i in after["tracking"] if i not in completed]
    progress_changed = after["variables"] != before["variables"]
    if completed or progress_changed:
        definitions = None
        if progress_changed:
            definitions = lifecycle._native(db, [moon_weekly_prerequisite.WEEKLY])
        storage.store(db, character["id"], after)
        packets += wire.changes(
            character["id"],
            before,
            after,
            objectives,
            completed,
            now_ms,
            definitions=definitions,
        )
    packets += drain_rewards(db, store, character)
    return dict(packets=packets, completed=completed, credited=credited)
