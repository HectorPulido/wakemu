"""Selected-character Moon hunts on the installed archmonster family regions."""

from . import source_quest_encounters as source

MAP = 999


def return_guidance(owner, groups, receipts):
    """Point to existing personal targets in the owner's available actor snapshot."""
    from wakfu_server.ecology_feedback import information

    hunts = {
        row["id"]: row
        for row in source._all_bindings()
        if row["source"]["type"] == source.REGIONAL_HUNT
        and row["source"]["map_id"] == MAP
        and row["quest_id"] == 3572
    }
    positions = {}
    for group in groups:
        key = tuple(group["key"])
        receipt = receipts.get(key)
        if key[:2] != (MAP, 0) or not receipt or receipt["owner"] != owner:
            continue
        hunt = hunts.get(receipt.get("binding"))
        if not hunt or len(group["members"]) != 1:
            continue
        member = group["members"][0]
        if member["ref"] == hunt["roster"][0]["reference"] and receipt.get(
            "source_sha256"
        ) == source._source_digest(hunt):
            positions[hunt["objective_id"]] = f"({member['x']}, {member['y']})"
    if not positions:
        return ()
    places = " and ".join(positions[key] for key in sorted(positions))
    target = "archmonster" if len(positions) == 1 else "archmonsters"
    return (information(f"Look for your Moon {target} near {places}."),)


def validate_population(row):
    """Bind native species and family to the actual installed public province."""
    from wakfu_server import monsters, native_catalog
    from wakfu_server.paths import DATA_ROOT

    hunt = row["regional_hunt"]
    native = monsters.reference(row["roster"][0]["reference"])
    ecology = native_catalog.load(DATA_ROOT / "ecology-regions.json")
    regions = [
        region
        for area in ecology
        if area["map_id"] == row["source"]["map_id"]
        for region in area["regions"]
        if region["region_id"] == hunt["region_id"]
    ]
    if (
        len(regions) != 1
        or native["family_id"] != hunt["family_id"]
        or hunt["family_id"]
        not in {entry["family_id"] for entry in regions[0]["monster_families"]}
        or not native["native_abilities"]
        or not 0 < native["min_level"] <= native["max_level"]
    ):
        raise ValueError("Moon hunt does not match its installed family region")
    return native


def outside_region(row, geometry, origin):
    """Exclude nearby anchors and footprints in a different native province."""
    from wakfu_server.territory_cells import region_at

    region = row["regional_hunt"]["region_id"]
    rejected = set()
    ox, oy, _ = origin
    for cell in geometry.cells:
        x, y, _ = cell
        # Ordinary source placement checks candidates within four tiles.
        # Include the surrounding footprint surface in the exclusion set.
        if abs(x - ox) + abs(y - oy) > 8:
            continue
        try:
            same_region = region_at(geometry.map_id, x, y) == region
        except ValueError:
            same_region = False
        if not same_region:
            rejected.add(cell)
    return rejected


def poll(store, groups, account, generation, location):
    """Offer the next personal hunt in the current authentic Moon region."""
    from wakfu_server.environment_interactions import _guard
    from wakfu_server.paid_containers import _leased_owner
    from wakfu_server.combat_geometry import published_geometry
    from wakfu_server.combat_monster_world import spawn_group
    from wakfu_server.territory_cells import region_at

    with groups.lock, store.connection() as db:
        _leased_owner(store, db, account, generation, location)
        character = store.character(account, location["id"], db)
        if (character["map_id"], character["instance_id"]) != (MAP, 0):
            return ()
        point = tuple(character[key] for key in "xyz")
        try:
            region = region_at(MAP, point[0], point[1])
        except ValueError:
            return ()
        rows = [
            row
            for row in source._all_bindings()
            if row["source"]["type"] == source.REGIONAL_HUNT
            and row["source"]["map_id"] == MAP
            and row["regional_hunt"]["region_id"] == region
        ]
        if not rows:
            return ()
        _guard(db, location["id"])
        for row in rows:
            if (
                source._publication(db, row) is None
                or source._eligible(db, store, character, row) is None
            ):
                continue
            existing = db.execute(
                "SELECT 1 FROM character_achievement_events WHERE character_id=%s AND event_key=%s",
                (character["id"], source._spawn_key(row)),
            ).fetchone()
            if existing is not None:
                return ()
            if point not in published_geometry(MAP).cells:
                return ()
            # The source spawn uses the normal region-local terrain/footprint and
            # durable owner/group receipts used by other private public hunts.
            try:
                with db.transaction():
                    receipt = source._spawn(db, store, groups, character, row)
            except source.SourceFormationUnavailable:
                return ()
            return (
                (
                    12608,
                    spawn_group(receipt["members"], group_id=receipt["group_key"][2]),
                ),
            )
    return ()
