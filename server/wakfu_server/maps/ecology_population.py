"""Authoritative population reads and World-owned ecology proposal commits.

Unknown native surfaces remain explicit; incomplete reads never certify
equilibrium or grant ecological rewards."""

from .ecology_population_kernel import MAX_ROWS, accumulate
from .planting_cells import surface
from .planting import RESOURCES
from .monsters import reference
from .resource_domains import is_fixed_resource
from .environmental_group_ecology import exclusion_sql


def quest_source_groups(db, map_id, instance_id, groups):
    """Identify finite dungeon rooms and quest encounters by durable receipt."""
    from .npc_actor_identity import MINIMUM, MAXIMUM

    # Both ordinary and story dungeon rooms have exact group receipts.
    # Room progression may already have advanced by combat settlement.
    owned = set()
    if instance_id and groups:
        rooms = db.execute(
            "SELECT group_id FROM dungeon_room_spawn_receipts "
            "WHERE asset_map_id=%s AND instance_id=%s AND group_id=ANY(%s)",
            (map_id, instance_id, [row["group_id"] for row in groups]),
        )
        owned.update((map_id, instance_id, row["group_id"]) for row in rooms)
    # Quest sources allocate a durable NPC actor block. The ID range narrows
    # the lookup only. Ordinary creatures can share the same range and breed.
    candidates = [
        dict(key=(map_id, instance_id, row["group_id"]), members=row["members"])
        for row in groups
        if any(MINIMUM <= -member["id"] <= MAXIMUM for member in row["members"])
        and (map_id, instance_id, row["group_id"]) not in owned
    ]
    if not candidates:
        return owned
    from wakfu_server.achievements.source_quest_encounters import group_owners

    return owned.union(group_owners(db, candidates))


def snapshot(
    db,
    map_id,
    instance_id,
    *,
    locate=surface,
    kinds=("plant", "monster"),
    exclude_unassigned=False
):
    """Exclude native region -1 only when explicitly requested by a trusted locator.

    Default strict behavior remains unchanged for reward/equilibrium consumers.
    Zero, missing, malformed and unresolved regions never become empty counts.
    """
    if type(map_id) is not int or not 0 < map_id < 2**31:
        raise ValueError("Invalid ecology map")
    if type(instance_id) is not int or not 0 <= instance_id < 2**63:
        raise ValueError("Invalid ecology instance")
    if (
        type(kinds) is not tuple
        or not kinds
        or len(set(kinds)) != len(kinds)
        or any(kind not in ("plant", "monster") for kind in kinds)
    ):
        raise ValueError("Invalid ecology population kinds")
    if type(exclude_unassigned) is not bool:
        raise ValueError("Invalid unassigned ecology population policy")
    regions, unresolved, resolved = {}, [], []

    def add(kind, identity, family, position):
        try:
            region_id = locate(map_id, *position)["region_id"]
        except ValueError:
            unresolved.append((kind, identity))
            return
        if exclude_unassigned and type(region_id) is int and region_id == -1:
            return
        if type(region_id) is not int or region_id <= 0:
            unresolved.append((kind, identity))
            return
        resolved.extend((region_id, kind == "monster", family))
        if len(resolved) == MAX_ROWS * 3:
            accumulate(regions, resolved)
            resolved.clear()

    plants = (
        db.execute(
            "SELECT resource_uid,resource_reference,x,y,z FROM planted_resources "
            "WHERE map_id=%s AND instance_id=%s AND stage NOT IN (0,16)",
            (map_id, instance_id),
        )
        if "plant" in kinds
        else ()
    )
    for row in plants:
        definition = RESOURCES[row["resource_reference"]]
        # A planted monster seed is not yet a living monster.
        if not definition["monster_resource"] and not is_fixed_resource(
            row["resource_reference"]
        ):
            add(
                "plant",
                row["resource_uid"],
                definition["family_id"],
                tuple(row[key] for key in ("x", "y", "z")),
            )
    groups = list(
        db.execute(
            "SELECT group_id,members FROM combat_groups WHERE map_id=%s AND instance_id=%s "
            "AND status!='defeated' AND " + exclusion_sql(active_only=True) + " "
            "AND NOT EXISTS(SELECT 1 FROM objectives_public_hunts h "
            "WHERE h.map_id=combat_groups.map_id AND combat_groups.instance_id=0 "
            "AND h.group_id=combat_groups.group_id) "
            "AND NOT EXISTS(SELECT 1 FROM developer_item_test_groups t WHERE "
            "(t.map_id,t.instance_id,t.group_id)=(combat_groups.map_id,combat_groups.instance_id,combat_groups.group_id))",
            (map_id, instance_id),
        )
        if "monster" in kinds
        else ()
    )
    owned = quest_source_groups(db, map_id, instance_id, groups)
    for group in groups:
        if owned and (map_id, instance_id, group["group_id"]) in owned:
            continue
        for member in group["members"]:
            add(
                "monster",
                member["id"],
                reference(member["ref"])["family_id"],
                tuple(member[key] for key in ("x", "y", "z")),
            )
    accumulate(regions, resolved)
    return {"regions": regions, "unresolved": unresolved, "complete": not unresolved}


def apply(store, groups, harvests, world, proposal, *, world_epoch):
    """Live world owner applies one revalidated proposal under existing fences."""
    if proposal.get("world_epoch") != world_epoch:
        return "stale"
    kind = proposal.get("kind")
    if kind not in ("corpse_expiry", "initial_population", "initial_publish"):
        raise ValueError("Unknown ecology population proposal")
    # Match combat settlement and harvesting lock order. Never call the worker
    # or rebuild map geometry while either live-world fence is held.
    with groups.lock, harvests.lock:
        if kind == "corpse_expiry":
            from .monster_corpses import publish_expiry

            with store.connection() as db, db.transaction():
                return publish_expiry(
                    db,
                    proposal,
                    lambda map_id, instance_id, packet: world.emit_location_batch(
                        map_id, instance_id, (packet,), require_all=True
                    ),
                )
        from .monster_initial_population import apply_prepared, publish_prepared

        if kind == "initial_publish":
            return publish_prepared(
                store,
                proposal,
                lambda map_id, instance_id, packets: world.emit_location_batch(
                    map_id, instance_id, packets, require_all=True
                ),
            )

        return apply_prepared(store, groups, proposal)
