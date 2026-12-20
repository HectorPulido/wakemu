"""Native achievement rewards inside a caller-owned, authorized transaction.

The caller locks account before character and owns replay protection, savepoints,
commit and publication. Capacity errors do not mutate inventory. Item rewards preflight all eligible bags and merge only identical plain stacks.
"""

from psycopg.pq import TransactionStatus

HAVEN_RANCH_STARTER_REWARDS = {
    10591: 33032,
    10592: 33077,
    10593: 33116,
    10594: 33111,
    10595: 33112,
}
WABBIT_ROYAL_ITEM_REWARDS = {
    2731: (1409, 17527, 9728),
    3399: (1409, 18385, 9729),
    9728: (5169, 17527, 2731),
    9729: (5169, 18385, 3399),
}


class RewardCapacity(ValueError):
    """The native reward fits no eligible inventory capacity; retry later."""


class BagRewardCapacity(RewardCapacity):
    """Ordinary bag space can unblock this reward, unlike quest inventory."""

    def __init__(self, message, *, available=None):
        super().__init__(message)
        self.available = available


def validate(reward):
    """Validate the installed aJP representation without coercing native values."""
    if not isinstance(reward, dict):
        raise ValueError("Invalid achievement reward")
    kind, parameters = reward.get("aeV"), reward.get("ckl")
    if type(kind) is int and kind == 10:
        from . import frigost_klime_recipes

        if not frigost_klime_recipes.valid_reward(reward):
            raise ValueError("Unreviewed native recipe reward")
        return kind, tuple(parameters)
    if type(kind) is not int or kind not in (2, 3, 5, 6, 11, 12, 15, 16, 17):
        raise ValueError("Unsupported native achievement reward")
    if not isinstance(parameters, (list, tuple)) or len(parameters) not in (
        (2, 3) if kind == 5 else (1,)
    ):
        raise ValueError("Invalid native achievement reward arity")
    amounts = parameters[:2] if kind == 5 else parameters
    if any(type(value) is not int or not 0 < value < (1 << 31) for value in amounts):
        raise ValueError("Invalid native achievement reward parameters")
    if kind == 5 and len(parameters) == 3:
        from wakfu_server.item_binding import validate_override

        validate_override(parameters[2])
    if kind == 2 and parameters[0] > 65535:
        raise ValueError("Native title identity exceeds unsigned16")
    if kind in (11, 15) and (
        type(reward.get("ckk")) is not bool
        or type(reward.get("d")) is not int
        or reward["d"] <= 0
    ):
        raise ValueError(
            "Native scoped rewards require an exact reward identity and scope"
        )
    if kind == 16:
        from wakfu_server.spells import COMMON_ITEM_SPELLS

        if parameters[0] not in COMMON_ITEM_SPELLS:
            raise ValueError("Native spell reward has no reviewed ownership domain")
        if parameters[0] == 6327 and reward.get("d") != 6908:
            raise ValueError("Marrow Bone requires its original native reward")
        if (
            reward.get("ckk") is not False
            or type(reward.get("d")) is not int
            or reward["d"] <= 0
        ):
            raise ValueError(
                "Native spell reward requires its original identity and scope"
            )
    if kind == 17:
        from .scaled_xp import _payload

        _payload(reward)
    return kind, tuple(parameters)


def grant(db, store, character, reward, *, entitlement=None):
    """Grant one qualified aJP reward and return native publication packets.

    Only the qualified catalog should call this function. The caller authorizes
    the durable participant, including offline heroes. No selected-session
    requirement is imposed on earned settlement rewards. After draining pending
    rewards at login, reload the character before building its absolute XP,
    inventory and journal bootstrap. XP delta packets precede absolute XP state.
    """
    if db.info.transaction_status != TransactionStatus.INTRANS:
        raise ValueError("Achievement rewards require an active transaction")
    kind, parameters = validate(reward)
    if kind == 10:
        from . import frigost_klime_recipes

        return frigost_klime_recipes.learn(db, character["account_id"])
    if kind == 11:
        return _kamas(db, character, reward, entitlement)
    if kind == 12:
        from wakfu_server.guild_progression import grant_achievement_reward

        grant_achievement_reward(db, store, character, reward, entitlement)
        return []  # Normal revisioned guild outbox publishes the current model.
    if kind == 2:
        return _title(db, character, parameters[0])
    if kind == 3:
        return _emote(db, character, parameters[0])
    if kind == 6:
        from .flat_xp import amount

        earned = amount(db, character, reward, entitlement)
        return [] if earned == 0 else _xp(db, store, character, earned)
    if kind == 15:
        return _zaap(db, character, reward, entitlement)
    if kind == 16:
        return _spell(db, character, reward, entitlement)
    if kind == 17:
        from .scaled_xp import amount

        # The native percentage and earned real level are priced at enqueue,
        # before delivery retries or other XP rewards can change the level.
        earned = amount(db, character, reward, entitlement)
        return [] if earned is None else _xp(db, store, character, earned)
    reward_id = reward.get("d")
    if kind == 5 and type(reward_id) is int and reward_id in WABBIT_ROYAL_ITEM_REWARDS:
        if not _wabbit_item_required(db, character, reward, entitlement):
            return []
    if (
        kind == 5
        and type(reward_id) is int
        and reward_id in HAVEN_RANCH_STARTER_REWARDS
    ):
        if (
            reward.get("ckk") is not True
            or parameters != (HAVEN_RANCH_STARTER_REWARDS[reward_id], 1)
            or not isinstance(entitlement, dict)
            or entitlement.get("achievement_id") != 5708
            or entitlement.get("cycle_key") != "once"
        ):
            raise ValueError("Invalid native Haven Place starter reward entitlement")
        if not _reserve_native_reward(db, character, reward, entitlement):
            return []
    return _item(db, store, character, *parameters)


def _wabbit_item_required(db, character, reward, entitlement):
    """Resolve a shared royal reward against exact delivered account history."""
    quest, reference, counterpart_key = WABBIT_ROYAL_ITEM_REWARDS[reward["d"]]
    if (
        reward["ckl"] != [reference, 1]
        or reward["ckk"] is not False
        or not isinstance(entitlement, dict)
        or entitlement.get("achievement_id") != quest
        or entitlement.get("cycle_key") != "once"
    ):
        raise ValueError("Invalid Wabbit royal item reward entitlement")
    if not _reserve_native_reward(db, character, reward, entitlement):
        return False
    keys = [str(counterpart_key)]
    # The legacy offer is once per account for each shared item. A modern-only
    # account retains the original payout on each qualifying character.
    if quest == 1409:
        keys.append(str(reward["d"]))
    return (
        db.execute(
            "SELECT 1 FROM characters c JOIN character_achievement_reward_outbox r "
            "ON r.character_id=c.id WHERE c.account_id=%s AND r.cycle_key='once' "
            "AND r.reward_key=ANY(%s) AND r.delivered_at IS NOT NULL "
            "AND ((r.achievement_id=1409 AND r.reward_key IN ('2731','3399')) "
            "OR (r.achievement_id=5169 AND r.reward_key IN ('9728','9729'))) "
            "AND r.payload->'aeV'='5'::jsonb AND r.payload->'ckk'='false'::jsonb "
            "AND r.payload->'ckl'=jsonb_build_array(%s::integer,1) LIMIT 1",
            (character["account_id"], keys, reference),
        ).fetchone()
        is None
    )


def _kamas(db, character, reward, entitlement):
    """Original ckk is account-reward scope, independently of character XP.

    The database is the server boundary, as for account wallets and character
    achievement outboxes. Claim, wallet update and outbox acknowledgement share
    the caller transaction/savepoint. An existing account claim still permits
    this character's other reward rows to drain normally.
    """
    from wakfu_server.wire import account_kamas_update

    if not _reserve_native_reward(db, character, reward, entitlement):
        return []
    amount = reward["ckl"][0]
    wallet = db.execute(
        "UPDATE account_wallets SET kamas=kamas+%s WHERE account_id=%s AND kamas<=%s RETURNING kamas",
        (amount, character["account_id"], (2**63 - 1) - amount),
    ).fetchone()
    if wallet is None:
        raise ValueError("Native currency wallet missing or overflowing")
    return [(12753, account_kamas_update(wallet["kamas"]))]


def _reserve_native_reward(db, character, reward, entitlement):
    """Verify the pending outbox entry and reserve its account scope if needed."""
    from . import storage
    from psycopg.types.json import Jsonb

    if (
        not isinstance(entitlement, dict)
        or type(entitlement.get("achievement_id")) is not int
        or entitlement.get("reward_key") != str(reward["d"])
        or entitlement.get("payload") != reward
    ):
        raise ValueError("Native reward requires its durable outbox entitlement")
    account = db.execute(
        "SELECT id FROM accounts WHERE id=%s FOR UPDATE", (character["account_id"],)
    ).fetchone()
    owner = db.execute(
        "SELECT id FROM characters WHERE id=%s AND account_id=%s "
        "AND deleted_at IS NULL FOR UPDATE",
        (character["id"], character["account_id"]),
    ).fetchone()
    if account is None or owner is None:
        raise ValueError("Native reward requires an owned character")
    pending = db.execute(
        "SELECT payload,delivered_at FROM character_achievement_reward_outbox "
        "WHERE character_id=%s AND achievement_id=%s AND cycle_key=%s AND reward_key=%s FOR UPDATE",
        (
            character["id"],
            entitlement["achievement_id"],
            entitlement.get("cycle_key"),
            str(reward["d"]),
        ),
    ).fetchone()
    if pending is None or storage._json(pending["payload"]) != storage._json(reward):
        raise ValueError("Missing native reward reservation")
    if pending["delivered_at"] is not None:
        return False
    if reward["ckk"]:
        inserted = db.execute(
            "INSERT INTO account_achievement_reward_claims "
            "(account_id,reward_id,achievement_id,character_id,payload) VALUES(%s,%s,%s,%s,%s) "
            "ON CONFLICT(account_id,reward_id) DO NOTHING RETURNING reward_id",
            (
                character["account_id"],
                reward["d"],
                entitlement["achievement_id"],
                character["id"],
                Jsonb(reward),
            ),
        ).fetchone()
        if inserted is None:
            previous = db.execute(
                "SELECT achievement_id,payload FROM account_achievement_reward_claims "
                "WHERE account_id=%s AND reward_id=%s",
                (character["account_id"], reward["d"]),
            ).fetchone()
            if previous is None or storage._json(previous["payload"]) != storage._json(
                reward
            ):
                raise ValueError("Native account reward identity changed")
            return False
    return True


def _item(db, store, character, reference, quantity, binding_type=None):
    from wakfu_server.inventory_move import ACQUISITION_STACKS as STACKS
    from wakfu_server.inventory_uids import allocate
    from wakfu_server.inventory_elements import create, save

    from wakfu_server.items import quest_inventory, account_quest_inventory

    if reference in account_quest_inventory.REFERENCES:
        from wakfu_server.characters.exploration_secrets import account_packet

        try:
            account_quest_inventory.grant(
                db, character["account_id"], reference, quantity
            )
        except quest_inventory.QuestCapacity as error:
            raise RewardCapacity(str(error)) from error
        return [account_packet(db, character["account_id"])]

    if reference in quest_inventory.REFERENCES:
        try:
            result = quest_inventory.grant(db, character["id"], reference, quantity)
        except quest_inventory.QuestCapacity as error:
            raise RewardCapacity(str(error)) from error
        return [result["quest_packet"]]
    rule = STACKS.get(reference)
    if rule is None or type(rule.get("maximum")) is not int or rule["maximum"] < 1:
        raise ValueError("Missing native reward item stack rule")
    maximum = min(rule["maximum"], 32767)
    # Native mounts are individual units even when a catalog stack rule differs.
    is_mount = (
        db.execute(
            "SELECT 1 FROM mount_item_models WHERE reference=%s", (reference,)
        ).fetchone()
        is not None
    )
    is_pet = (
        db.execute(
            "SELECT 1 FROM native_pet_models WHERE reference=%s", (reference,)
        ).fetchone()
        is not None
    )
    if is_mount or is_pet:
        maximum = 1
    from wakfu_server.combat_drop_delivery import (
        _container_can_hold,
        _effective_bound,
        _identified_uids,
        _save_binding,
        _template_bound,
        _item_proto,
    )
    from wakfu_server.inventory_elements import hydrate, masks
    from wakfu_server.item_binding import hydrate as hydrate_bindings
    import struct

    containers = [
        dict(row)
        for row in db.execute(
            "SELECT * FROM inventory_containers WHERE character_id=%s ORDER BY kind,uid FOR UPDATE",
            (character["id"],),
        ).fetchall()
    ]
    eligible = [bag for bag in containers if _container_can_hold(bag, character["id"])]
    items = hydrate(
        db,
        [
            dict(row)
            for row in db.execute(
                "SELECT * FROM inventory_items WHERE character_id=%s ORDER BY uid FOR UPDATE",
                (character["id"],),
            ).fetchall()
        ],
    )
    hydrate_bindings(db, items)
    bindings = {item["uid"]: item.get("bound", False) for item in items}
    # Only saved equipment is needed here. Reloading the complete character
    # also rebuilds the journal, pets, social state and inventory for each item.
    from wakfu_server.craft_planner import _equipped_uids

    builds = db.execute(
        "SELECT encode(b.equipment,'hex') AS equipment FROM characters c "
        "LEFT JOIN character_builds b ON b.character_id=c.id "
        "WHERE c.id=%s AND c.account_id=%s AND c.deleted_at IS NULL",
        (character["id"], character["account_id"]),
    ).fetchall()
    if not builds:
        raise ValueError("Missing owned reward character")
    excluded = _equipped_uids(row for row in builds if row["equipment"] is not None)
    excluded.update(_identified_uids(db, items))
    selection = create(reference)
    selected_masks = None if selection is None else masks(selection)
    bound = _template_bound(reference)
    expected_binding_type = binding_type
    if expected_binding_type is None:
        from wakfu_server.combat_drop_delivery import _template_binding

        expected_binding_type = _template_binding(reference)[1]
    if binding_type is not None:
        bound = binding_type in (2, 4, 6, 8)
    eligible_ids = {bag["uid"] for bag in eligible}
    compatible = []
    for item in items:
        item["bound"] = bindings.get(item["uid"], False)
        if (
            not is_mount
            and not is_pet
            and rule["minimal_mergeable"]
            and item["container"] in eligible_ids
            and item["uid"] not in excluded
            and item["reference"] == reference
            and _effective_bound(item) == bound
            and item.get("binding_type", 0) == expected_binding_type
            and masks(item) == selected_masks
        ):
            compatible.append(item)
    merges, placements = _plan_item_capacity(
        eligible, items, compatible, quantity, maximum
    )
    packets = []
    for item, amount in merges:
        db.execute(
            "UPDATE inventory_items SET quantity=quantity+%s WHERE uid=%s",
            (amount, item["uid"]),
        )
        packets.append((12470, struct.pack(">qh", item["uid"], amount)))
    for bag, slot, amount in placements:
        uid = allocate(db)
        db.execute(
            "INSERT INTO inventory_items(uid,character_id,reference,quantity,container,slot) "
            "VALUES(%s,%s,%s,%s,%s,%s)",
            (uid, character["id"], reference, amount, bag["uid"], slot),
        )
        item = dict(
            db.execute("SELECT * FROM inventory_items WHERE uid=%s", (uid,)).fetchone()
        )
        if selection is not None:
            save(db, uid, selection)
            item.update(selection)
        _save_binding(db, uid, reference, bound)
        item["bound"] = bound
        if binding_type is not None:
            from wakfu_server.item_binding import save_override

            item["binding_type"], item["bound"] = save_override(
                db, uid, reference, binding_type
            )
        if is_mount:
            from wakfu_server.mount_inventory import initialize

            item["mount"] = initialize(db, uid, character["id"], store.now())
        if is_pet:
            from wakfu_server.pet_inventory import initialize

            item["pet"] = initialize(db, uid, character["id"], store.now())
        proto = _item_proto(item)
        packets.append(
            (
                12471,
                struct.pack(">qhI", item["container"], item["slot"], len(proto))
                + proto
                + b"\x01",
            )
        )
    return packets


def _plan_item_capacity(containers, items, compatible, quantity, maximum):
    """Preflight the complete reward without allocating UIDs or mutating rows."""
    remaining = quantity
    merges, placements = [], []
    for item in compatible:
        amount = min(remaining, max(0, maximum - item["quantity"]))
        if amount:
            merges.append((item, amount))
            remaining -= amount
    occupied = {(item["container"], item["slot"]) for item in items}
    for bag in containers:
        for slot in range(bag["capacity"]):
            if remaining == 0:
                break
            if (bag["uid"], slot) in occupied:
                continue
            amount = min(remaining, maximum)
            placements.append((bag, slot, amount))
            remaining -= amount
    if remaining:
        raise BagRewardCapacity(
            "Insufficient eligible inventory capacity for achievement reward",
            available=quantity - remaining,
        )
    return merges, placements


def _spell(db, character, reward, entitlement):
    """Native GIVE_PLAYER_SPELL notification; retained-item eligibility persists.

    Original reward order can put this before its scroll. The knowledge packet
    does not consume or fabricate that scroll. The native item/level predicate
    remains authoritative when the book, saved deck and real cast are resolved.
    """
    import struct
    from wakfu_server.spells import COMMON_ITEM_SPELLS, published_item_spell_references
    from wakfu_server.combat_common_spell_catalog import effects

    reference = reward["ckl"][0]
    if reference not in published_item_spell_references() or (
        COMMON_ITEM_SPELLS[reference]["kind"] == "active"
        and reference not in effects()["spell_references"]
    ):
        raise ValueError("Native spell reward effect domain is not published")
    if (
        not isinstance(entitlement, dict)
        or entitlement.get("payload") != reward
        or entitlement.get("reward_key") != str(reward["d"])
        or (reference == 6327 and entitlement.get("achievement_id") != 3886)
    ):
        raise ValueError("Native spell reward requires its earned outbox entitlement")
    pending = db.execute(
        "SELECT payload,delivered_at FROM character_achievement_reward_outbox "
        "WHERE character_id=%s AND achievement_id=%s AND cycle_key=%s AND reward_key=%s FOR UPDATE",
        (
            character["id"],
            entitlement["achievement_id"],
            entitlement["cycle_key"],
            entitlement["reward_key"],
        ),
    ).fetchone()
    if pending is None or pending["payload"] != reward:
        raise ValueError("Missing exact native spell reward entitlement")
    if pending["delivered_at"] is not None:
        return []
    if character["level"] < COMMON_ITEM_SPELLS[reference]["unlock_level"]:
        raise ValueError("Native spell reward requires its original real level")
    return [
        (
            12503,
            struct.pack(
                ">qiqh",
                character["id"],
                reference,
                (character["id"] << 32) | reference,
                character["level"],
            ),
        )
    ]


def _title(db, character, title_id):
    from psycopg.types.json import Jsonb
    from wakfu_server.cosmetics import OwnedCosmetics
    from wakfu_server.cosmetic_store import load
    from wakfu_server.cosmetic_learning import snapshot

    record = load(db, character["account_id"])
    if record is None:
        raise ValueError("Missing account cosmetic schema")
    if any(row[:2] == (7, title_id) for row in record.items):
        return [snapshot(record)]
    record = OwnedCosmetics(
        record.account_id,
        record.items + ((7, title_id, 0, 0),),
        record.selections,
        record.inactive_characters,
        record.costumes,
        record.single_selections,
    )
    if character["id"] not in dict(record.selections):
        record = record.equip_finishers(character, ())
    db.execute(
        "INSERT INTO account_cosmetics(account_id,record) VALUES(%s,%s) "
        "ON CONFLICT(account_id) DO UPDATE SET record=EXCLUDED.record,"
        "revision=account_cosmetics.revision+1",
        (character["account_id"], Jsonb(record.to_record())),
    )
    return [snapshot(record)]


def _emote(db, character, emote_id):
    import struct
    from wakfu_server import emotes

    if not db.execute(
        "SELECT 1 FROM native_emote_definitions WHERE emote_id=%s", (emote_id,)
    ).fetchone():
        raise ValueError("Missing native achievement emote definition")
    created = db.execute(
        "INSERT INTO account_emote_knowledge(account_id,emote_id) VALUES(%s,%s) "
        "ON CONFLICT(account_id,emote_id) DO NOTHING RETURNING emote_id",
        (character["account_id"], emote_id),
    ).fetchone()
    packets = []
    if created is not None:
        packets.append((12266, struct.pack(">iB", emote_id, 1)))
    packets.append(emotes.snapshot(db, character["account_id"]))
    return packets


def _xp(db, store, character, amount):
    """Persist fixed earned XP; caller publishes final absolute state afterward.

    The native 13613 notification adds a delta. It must precede the settlement's
    final absolute progression snapshot; outbox replays must not grant again.
    """
    from wakfu_server.progression import XP_BY_LEVEL
    from wakfu_server.combat_rewards import _initialize_health_for_durable_member
    from wakfu_server.combat_xp_gain import notification

    # Reload after other rewards in this transaction instead of trusting an old
    # character argument (several achievements may cross a level boundary).
    current = store.character(character["account_id"], character["id"], db)
    row = db.execute(
        "SELECT xp FROM character_progression WHERE character_id=%s FOR UPDATE",
        (character["id"],),
    ).fetchone()
    if row is None or type(row["xp"]) is not int or row["xp"] < 0:
        raise ValueError("Missing authoritative achievement XP progression")
    total = row["xp"] + amount
    if total >= (1 << 63):
        raise ValueError("Achievement XP exceeds native signed64 storage")
    level = max(
        current["level"],
        max(value for value, threshold in XP_BY_LEVEL.items() if threshold <= total),
    )
    db.execute(
        "UPDATE character_progression SET xp=%s WHERE character_id=%s",
        (total, character["id"]),
    )
    db.execute(
        "UPDATE characters SET level=%s WHERE id=%s AND account_id=%s",
        (level, character["id"], character["account_id"]),
    )
    if level != current["level"]:
        _initialize_health_for_durable_member(
            store, db, character["account_id"], character["id"]
        )
    packets = [
        notification(
            character["id"],
            {
                "character": {"id": character["id"]},
                "awarded": True,
                "xp": amount,
                "xp_info": {
                    "won_xp": amount,
                    "end_xp": total,
                    "start_level": current["level"],
                    "end_level": level,
                },
            },
        )
    ]
    if current["level"] < 30 <= level:
        from .rii_class_mission import reached_level

        packets.extend(reached_level(db, store, current, level))
    return packets


def _zaap(db, character, reward, entitlement):
    """Deliver original bdH.REGISTER_ZAAP to the existing account discovery set.

    This earned entitlement does not require a live session or authorize travel.
    Reward and discovery persistence share the caller's settlement transaction.
    """
    if (
        not isinstance(entitlement, dict)
        or type(entitlement.get("achievement_id")) is not int
        or entitlement.get("reward_key") != str(reward.get("d"))
        or entitlement.get("payload") != reward
    ):
        raise ValueError("Native transport reward requires its earned entitlement")
    from . import storage
    from .service import _owner

    _owner(db, character)
    pending = db.execute(
        "SELECT payload,delivered_at FROM character_achievement_reward_outbox "
        "WHERE character_id=%s AND achievement_id=%s AND cycle_key=%s "
        "AND reward_key=%s FOR UPDATE",
        (
            character["id"],
            entitlement["achievement_id"],
            entitlement.get("cycle_key"),
            str(reward["d"]),
        ),
    ).fetchone()
    if pending is None or storage._json(pending["payload"]) != storage._json(reward):
        raise ValueError("Missing native transport reward reservation")
    if pending["delivered_at"] is not None:
        return []
    from wakfu_server.native_transports import ZAAPS, OBJECTS
    from wakfu_server.transport_discovery import discovery_packet

    identity = reward["ckl"][0]
    if identity not in ZAAPS or identity not in OBJECTS:
        raise ValueError("Native transport reward refers to an unknown Zaap")
    inserted = db.execute(
        "INSERT INTO transport_discoveries(account_id,kind,transport_id) "
        "VALUES(%s,1,%s) ON CONFLICT(account_id,kind,transport_id) "
        "DO NOTHING RETURNING transport_id",
        (character["account_id"], identity),
    ).fetchone()
    return [] if inserted is None else [discovery_packet(1, identity)]
