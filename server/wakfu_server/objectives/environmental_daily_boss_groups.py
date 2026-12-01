"""Attest daily objectives that name a native final-room group."""

from collections import Counter

from wakfu_server import dungeon_entry_paths
from wakfu_server.dungeon_runtime_config import pinned_configuration

POLICY = "wakemu.daily-hunter-native-final-boss-group-v1"
HENCHMEN_POLICY = "wakemu.daily-hunter-native-final-nox-henchmen-v1"
POLICIES = frozenset((POLICY, HENCHMEN_POLICY))
MINIMUM_AUTHORITY = "wakemu-reconstruction:original-native-category-bracket-minimum"
REWARD_POLICY = "fixed-native-parameter-no-booster"
NOX_FORMATION = (
    (5715, "monster", 2),
    (5716, "monster", 2),
    (5717, "monster", 3),
    (5718, "boss", 1),
)


def load(db, contract, targets, rewards, *, attest):
    key = (contract["definition_id"], contract["version"])
    henchmen = contract.get("interpretation_policy", POLICY) == HENCHMEN_POLICY
    if henchmen:
        query = (
            "SELECT *,target_references AS boss_references "
            "FROM recurring_hunter_daily_nox_henchmen_authority "
            "WHERE definition_id=%s AND version=%s"
        )
    else:
        query = (
            "SELECT * FROM recurring_hunter_daily_group_authority "
            "WHERE definition_id=%s AND version=%s"
        )
    authority = db.execute(
        query,
        key,
    ).fetchone()
    references = tuple(row["boss_reference"] for row in targets)
    if (
        authority is None
        or tuple(sorted(authority["boss_references"])) != references
        or len(references) != (3 if henchmen else 4)
        or len(set(references)) != len(references)
        or contract["required_distinct"] != len(references)
        or authority["minimum_level"] != contract["minimum_level"]
        or authority["minimum_level_authority"] != MINIMUM_AUTHORITY
        or authority["reward_policy"] != REWARD_POLICY
        or len(rewards) != 2
        or {row["native_type"] for row in rewards} != {5, 6}
        or set(authority["native_reward_order"])
        != {row["reward_id"] for row in rewards}
    ):
        raise ValueError("Daily boss group lacks its original objective authority")

    configuration = pinned_configuration(
        db, authority["route_key"], authority["route_policy_version"]
    )
    plan = configuration["compiled_plan"]
    rooms = dungeon_entry_paths.frozen_rooms(configuration)
    final = max(rooms, key=lambda room: room["order"], default=None)
    formation = (
        NOX_FORMATION
        if henchmen
        else tuple((reference, "boss", 1) for reference in authority["boss_references"])
    )
    if (
        plan["definition_id"] != authority["dungeon_definition_id"]
        or configuration["evidence_hashes"]["plan"] != authority["plan_sha256"]
        or final is None
        or final["order"] != authority["final_room_order"]
        or tuple(
            (row["ref_id"], row["role"], row["count"]) for row in final["monsters"]
        )
        != formation
    ):
        raise ValueError("Daily boss group lacks its exact native final formation")
    if henchmen and (
        (
            *key,
            contract["objective_id"],
            authority["category_id"],
            authority["henchman_family_id"],
            references,
        )
        != (5400, 1, 11110, 904, 1150, (5715, 5716, 5717))
        or (
            authority["dungeon_definition_id"],
            authority["route_key"],
            authority["route_policy_version"],
            authority["final_room_order"],
        )
        != (202, "native_dungeon_202", 1, 1)
        or tuple(
            configuration["route"][name]
            for name in (
                "entry_map_id",
                "entry_object_id",
                "destination_id",
                "start_map_id",
            )
        )
        != (1430, 35049, 4714, 1429)
    ):
        raise ValueError("Daily Nox Henchmen source differs from its native route")
    for index, (reference, role, count) in enumerate(formation):
        native = (
            {"native_property_id": 43}
            if role == "boss"
            else {"native_family_id": authority["henchman_family_id"]}
        )
        attest(
            authority["native_catalog_revision"],
            authority["monsters_path"],
            authority["monsters_sha256"],
            reference,
            authority["route_key"],
            authority["route_policy_version"],
            authority["plan_sha256"],
            authority["dungeon_definition_id"],
            authority["final_room_order"],
            **native,
            target_occurrences=((index, role, count),),
        )
    return dict(
        authority,
        catalog_hash=plan["document_sha256"],
        frozen_rooms=rooms,
        final_roster=tuple(
            ref for ref, _role, count in formation for _ in range(count)
        ),
    )


def winning_targets(fight_id, event, authority, run):
    """Require the whole attested formation in one authenticated terminal event."""
    if (
        event["fight_id"] != fight_id
        or event["completed_dungeon_id"] != authority["dungeon_definition_id"]
        or run["definition_id"] != authority["dungeon_definition_id"]
        or run["context_route_key"] != authority["route_key"]
        or run["context_policy_version"] != authority["route_policy_version"]
        or run["catalog_hash"] != authority["catalog_hash"]
        or run["room_order"] != authority["final_room_order"]
        or run["rooms"] != authority["frozen_rooms"]
        or ("henchman_family_id" in authority and run["branch_key"] is not None)
    ):
        return frozenset()
    references = authority["boss_references"]
    if Counter(reference for _, reference in event["original_monsters"]) != Counter(
        authority["final_roster"]
    ):
        return frozenset()
    return frozenset(references)
