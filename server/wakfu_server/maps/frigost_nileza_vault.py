"""Local server adapter for the native Nileza vault quest interactions."""

import struct
from collections import Counter

CHEST = (524, 18088, 109)
KEYS = (15859, 15860, 15861)
POROUS_SLIMSIS = 2392
COMPLEX_LOOT_CONSUMER = "frigost_nileza_vault_complex_drop"
LOOT_ROUTE = "quest-generic-524-18090-266"


def is_chest(rule):
    return (
        (rule.get("map_id"), rule.get("object_id"), rule.get("descriptor_id")) == CHEST
        and rule.get("wire_action") == 0
        and any(effect.get("effect_reference") == 534 for effect in rule["effects"])
        and any(effect.get("effect_reference") == 305 for effect in rule["effects"])
    )


def qualifies_loot_contract(row):
    return (
        row["quest_id"] == 1190
        and row["map_id"] == 524
        and row["monster_reference"] == 2388
        and row["item_reference"] == 15859
        and row["consumer"]
        == {
            "kind": COMPLEX_LOOT_CONSUMER,
            "objective_id": 2149,
            "quantity": 1,
            "route_key": LOOT_ROUTE,
        }
        and "public_group" not in row
        and "dungeon_final" not in row
    )


def validate_active_loot_contract(db, row):
    """Pin the delivered-item mission binding before accepting its complex row."""
    if db is None or not qualifies_loot_contract(row):
        raise ValueError("Unqualified Nileza Key of Life loot contract")
    active = db.execute(
        "SELECT p.document FROM mission_toolkit_active a "
        "JOIN mission_toolkit_profiles p USING(profile_id,version) "
        "WHERE a.profile_id=%s",
        ("frigost-nileza-vault",),
    ).fetchone()
    expected = dict(
        quest_id=1190,
        objective_id=2149,
        count="operation",
        maps=[524],
        event=dict(kind="combat_loot", reference=15859),
    )
    matches = (
        []
        if active is None
        else [
            binding
            for binding in active["document"]["bindings"]
            if set(binding) == {"id", *expected}
            and all(binding.get(key) == value for key, value in expected.items())
        ]
    )
    if len(matches) != 1:
        raise ValueError("Nileza Key of Life has no delivered-item mission binding")


def loot_eligible(db, row, *, character_id, encounter, configuration, originals):
    """Restrict the original roll to the exact unfinished owner and formation."""
    from wakfu_server.dungeon_achievement_authority import queries_from_snapshot

    topology = configuration.get("topology", {})
    controller = topology.get("owned_story_controller", {})
    rooms = topology.get("rooms", ())
    first_room = next((room for room in rooms if room.get("order") == 1), {})
    if (
        not qualifies_loot_contract(row)
        or encounter["context_route_key"] != LOOT_ROUTE
        or encounter["start_map_id"] != 524
        or encounter["room_order"] != 1
        or configuration.get("slug") != "frigost-nileza-vault"
        or topology.get("asset_map_id") != 524
        or controller.get("id") != "frigost-nileza-vault"
        or controller.get("map_id") != 524
        or controller.get("admission", {}).get("quest_id") != 1190
        or first_room.get("passive_targets") != [2392]
        or first_room.get("native_inert_combat_targets") != [2392]
        or Counter(monster["ref"] for monster in originals)
        != Counter({2388: 1, 2390: 1, 2392: 1})
    ):
        return False
    authority = db.execute(
        "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
        (character_id,),
    ).fetchone()
    if authority is None:
        return False
    queries = queries_from_snapshot(authority["snapshot"])
    if not queries["IsAchievementRunning"](1190) or queries[
        "IsAchievementObjectiveComplete"
    ](2149):
        return False
    return (
        db.execute(
            "SELECT 1 FROM character_quest_items WHERE character_id=%s "
            "AND reference=15859 AND quantity>0",
            (character_id,),
        ).fetchone()
        is None
    )


def consume_chest_keys(db, store, character):
    """Consume all three personal QUEST keys in the caller's action transaction."""
    from wakfu_server import dungeon_entry_payment, quest_inventory
    from wakfu_server.achievements import storage

    instance_id = character.get("instance_id")
    owner = (
        db.execute(
            "SELECT i.context_route_key,i.start_map_id,i.party_id,m.status,m.party_id AS member_party_id "
            "FROM dungeon_instances i JOIN dungeon_instance_members m USING(instance_id) "
            "WHERE i.instance_id=%s AND m.character_id=%s",
            (instance_id, character["id"]),
        ).fetchone()
        if type(instance_id) is int and instance_id > 0
        else None
    )
    members = (
        []
        if owner is None
        else db.execute(
            "SELECT character_id FROM dungeon_instance_members WHERE instance_id=%s "
            "AND status='active' ORDER BY character_id",
            (instance_id,),
        ).fetchall()
    )
    if (
        character.get("map_id") != 524
        or owner is None
        or owner["context_route_key"] != LOOT_ROUTE
        or owner["start_map_id"] != 524
        or owner["status"] != "active"
        or owner["member_party_id"] != owner["party_id"]
        or members != [dict(character_id=character["id"])]
    ):
        raise ValueError("Nileza's chest requires its actual single owned vault owner")

    from_before = store.character(character["account_id"], character["id"], db)
    progress = storage.load_locked(db, character["id"])
    if 1190 not in progress["running"] or 1190 in progress["completed"]:
        raise ValueError("Nileza's chest requires the active unfinished quest")
    quantities = {
        row["reference"]: row["quantity"]
        for row in quest_inventory.load(db, character["id"])
    }
    if any(quantities.get(reference, 0) < 1 for reference in KEYS):
        raise ValueError("Nileza's chest requires all three native keys")

    for reference in KEYS:
        dungeon_entry_payment.consume(db, (character["id"],), reference, 1)
    after = store.character(character["account_id"], character["id"], db)
    packets = quest_inventory.changes(from_before, after)
    from wakfu_server.items import account_quest_inventory

    if any(reference in account_quest_inventory.REFERENCES for reference in KEYS):
        from wakfu_server.characters.exploration_secrets import account_packet

        packets.append(account_packet(db, character["account_id"]))
    return after, packets


def settle_porous_slimsis_key(db, character, progress):
    """Award the locally reconstructed guaranteed 15861 source on its victory."""
    from wakfu_server.items import quest_inventory

    if (
        1190 not in progress["running"]
        or 2313 in progress["objectives"]
        or 1190 in progress["completed"]
    ):
        return []

    present = db.execute(
        "SELECT quantity FROM character_quest_items WHERE character_id=%s AND reference=15861",
        (character["id"],),
    ).fetchone()
    if present is not None:
        return []
    return [quest_inventory.grant(db, character["id"], 15861, 1)["quest_packet"]]
