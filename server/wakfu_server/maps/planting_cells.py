"""Installed native planting surfaces and territories (aIl.U/bMh.dV).

Open local-test policy relaxes species territory and ground suitability,
including ground zero. Native height resolution and occupancy still apply.
"""

from wakfu_server import native_catalog as protocol_catalog
from wakfu_server.native_source_singleflight import NativeSourceFlights
import json
from functools import lru_cache
from types import MappingProxyType
from .paths import DATA_ROOT
from .planting_context import region, bootstrap, display_families

GROUNDS = {
    r["ground_id"]: r
    for r in protocol_catalog.load(DATA_ROOT / "planting-grounds.json")
}
_cell_flights = NativeSourceFlights("catalog.planting_cells.singleflight_wait")


@lru_cache(maxsize=8)
def cells(map_id):
    path = DATA_ROOT / "planting-maps" / f"{int(map_id)}.json"
    if not protocol_catalog.exists(path):
        raise ValueError("Native planting surfaces unavailable")
    return _cell_flights.run(path, lambda: _index_cells(path))


def _index_cells(path):
    """Retain only the per-map index and share identical immutable surfaces."""
    rows = json.loads(protocol_catalog.read_bytes(path))["cells"]
    numbers, surfaces, result = {}, {}, {}
    for x, y, z, _partition, ground, territory in rows:
        if (
            type(x) is not int
            or type(y) is not int
            or type(z) is not int
            or type(ground) is not int
            or type(territory) is not int
        ):
            raise ValueError("Invalid native planting surface")
        key = z, ground, territory
        column = surfaces.get(key)
        if column is None:
            column = surfaces[key] = (
                MappingProxyType(dict(z=z, ground_id=ground, region_id=territory)),
            )
        point = numbers.setdefault(x, x), numbers.setdefault(y, y)
        # Keep every height in native order, including repeated surfaces.
        prior = result.get(point)
        result[point] = column if prior is None else prior + column
    return result


@lru_cache(maxsize=1)
def _ranch_cells():
    """Intersect exact planting heights with the installed native walk mesh."""
    map_id = 1440
    surfaces = cells(map_id)
    from .combat_terrain import map_geometry

    geometry = map_geometry(map_id)
    native = {tuple(cell) for cell in geometry.get("cells", ())}
    return {
        point: tuple(
            dict(row) for row in rows if (point[0], point[1], row["z"]) in native
        )
        for point, rows in surfaces.items()
    }


def private_surfaces(map_id, x, y):
    """Return exact native-height planting cells for private Ranch map1440."""
    if map_id != 1440 or any(type(value) is not int for value in (x, y)):
        raise ValueError("Invalid private Ranch planting cell")
    matches = _ranch_cells().get((x, y), ())
    if not matches:
        raise ValueError("Absent native Ranch planting surface")
    return [dict(row) for row in matches]


def assert_private_furniture_unoccupied(db, character, request, *, lock_owner=False):
    """Serialize furniture/building occupancy with the final planting commit."""
    if character.get("map_id") != 1440:
        raise ValueError("Private Ranch furniture occupancy requires map1440")
    owner_id = character.get("instance_id")
    if type(owner_id) is not int or owner_id <= 0:
        raise ValueError("Private Ranch requires its canonical host instance")
    if (
        lock_owner
        and db.execute(
            "SELECT character_id FROM haven_bags WHERE character_id=%s FOR UPDATE",
            (owner_id,),
        ).fetchone()
        is None
    ):
        raise ValueError("Private Ranch host no longer exists")
    if db.execute(
        "SELECT 1 FROM haven_ranch_furniture WHERE owner_character_id=%s "
        "AND map_id=1440 AND x=%s AND y=%s",
        (owner_id, request["x"], request["y"]),
    ).fetchone():
        raise ValueError("Planting surface contains Ranch furniture")
    owner = db.execute(
        "SELECT account_id FROM account_haven_bags WHERE character_id=%s",
        (owner_id,),
    ).fetchone()
    if owner is None:
        raise ValueError("Private Ranch has no canonical account binding")
    from wakfu_server.ranch_native_geometry import (
        building_footprint_cells,
        deployed_creature_cells,
    )

    buildings = db.execute(
        "SELECT * FROM account_ranch_buildings WHERE account_id=%s AND biome_id=%s",
        (owner["account_id"], 1),
    ).fetchall()
    if (request["x"], request["y"]) in building_footprint_cells(1, buildings):
        raise ValueError("Planting surface contains a native Ranch building")
    if (request["x"], request["y"]) in deployed_creature_cells(
        db, owner["account_id"], 1
    ):
        raise ValueError("Planting surface contains a deployed Ranch creature")


def assert_private_cell_unoccupied(store, character, request):
    """Keep Ranch planting inside native terrain and existing resource fences."""
    if character.get("map_id") != 1440:
        raise ValueError("Private Ranch planting requires map1440")
    private_surfaces(1440, request["x"], request["y"])
    cell = (
        character["map_id"],
        character["instance_id"],
        request["x"],
        request["y"],
    )
    with store.connection() as db:
        assert_private_furniture_unoccupied(db, character, request)
        if db.execute(
            "SELECT 1 FROM mining_vein_slots "
            "WHERE map_id=%s AND instance_id=%s AND x=%s AND y=%s AND enabled",
            cell,
        ).fetchone():
            raise ValueError("Planting surface is reserved for a mineral vein")
        if db.execute(
            "SELECT 1 FROM fishing_spot_slots "
            "WHERE map_id=%s AND instance_id=%s AND x=%s AND y=%s AND enabled",
            cell,
        ).fetchone():
            raise ValueError("Planting surface is reserved for a fishing spot")
        if db.execute(
            "SELECT 1 FROM planted_resources "
            "WHERE map_id=%s AND instance_id=%s AND x=%s AND y=%s",
            cell,
        ).fetchone():
            raise ValueError("Planting surface is occupied")


def surface(map_id, x, y, z):
    match = next((c for c in cells(map_id).get((x, y), []) if c["z"] == z), None)
    if match is None:
        raise ValueError("Unknown native planting height")
    return match


def suitability(ground_id, resource):
    ground = GROUNDS.get(ground_id)
    if ground is None:
        return 0
    # ffY.C: explicit resource override (including zero) precedes family.
    value = ground["resources"].get(str(resource["resource_reference"]))
    if value is None:
        value = ground["families"].get(str(resource["family_id"]), 0)
    return max(0, min(1, value / 100))


def position_context(
    character,
    *,
    monster_counts=None,
    plant_counts=None,
    test_monster_families=(),
    open_test_policy=False,
):
    cell = surface(character["map_id"], character["x"], character["y"], character["z"])
    return region_context(
        character,
        cell["region_id"],
        monster_counts=monster_counts,
        plant_counts=plant_counts,
        test_monster_families=test_monster_families,
        open_test_policy=open_test_policy,
    )


def region_context(
    character,
    region_id,
    *,
    monster_counts=None,
    plant_counts=None,
    test_monster_families=(),
    open_test_policy=False,
):
    """Encode a known native region independently of planting-cell availability."""
    definition = region(character["map_id"], region_id)
    allowed_monsters = set(display_families(definition, "monster"))
    allowed_plants = set(display_families(definition, "plant"))
    return bootstrap(
        character["map_id"],
        region_id,
        monster_counts={
            k: v for k, v in (monster_counts or {}).items() if k in allowed_monsters
        },
        plant_counts={
            k: v for k, v in (plant_counts or {}).items() if k in allowed_plants
        },
        test_monster_families=test_monster_families,
    )


def authorize(store, character, request, seed, resource, *, open_test_policy=False):
    if character.get("map_id") == 1440:
        from wakfu_server.haven_bag_garden import (
            is_private_garden,
            validate_target,
        )

        if not is_private_garden(character):
            raise ValueError("Merkalugar planting requires an active private Ranch")
        z = validate_target(character, request["x"], request["y"])
        assert_private_cell_unoccupied(store, character, request)
        return z
    # Request has no z. A unique suitable native surface is mandatory: never
    # guess upstairs/downstairs from the actor's present height.
    candidates = [
        c
        for c in cells(character["map_id"]).get((request["x"], request["y"]), [])
        if open_test_policy
        or (c["ground_id"] and suitability(c["ground_id"], resource) > 0)
    ]
    if open_test_policy and len(candidates) > 1:
        candidates = reachable_surfaces(character, request, candidates)
    if len(candidates) != 1:
        raise ValueError("Absent or ambiguous native planting surface")
    cell = candidates[0]
    with store.connection() as db:
        if db.execute(
            "SELECT 1 FROM mining_vein_slots "
            "WHERE map_id=%s AND instance_id=%s AND x=%s AND y=%s AND enabled",
            (character["map_id"], character["instance_id"], request["x"], request["y"]),
        ).fetchone():
            raise ValueError("Planting surface is reserved for a mineral vein")
        if db.execute(
            "SELECT 1 FROM fishing_spot_slots "
            "WHERE map_id=%s AND instance_id=%s AND x=%s AND y=%s AND enabled",
            (character["map_id"], character["instance_id"], request["x"], request["y"]),
        ).fetchone():
            raise ValueError("Planting surface is reserved for a fishing spot")
        if db.execute(
            "SELECT 1 FROM planted_resources WHERE map_id=%s AND instance_id=%s AND x=%s AND y=%s",
            (character["map_id"], character["instance_id"], request["x"], request["y"]),
        ).fetchone():
            raise ValueError("Planting surface is occupied")
    return cell["z"]


def reachable_surfaces(character, request, candidates):
    from collections import deque
    from .combat_terrain import map_geometry

    geometry = map_geometry(character["map_id"])
    edges = {}
    for start, end in geometry["edges"]:
        edges.setdefault(tuple(start), []).append(tuple(end))
    source = (character["x"], character["y"], character["z"])
    targets = {(request["x"], request["y"], c["z"]): c for c in candidates}
    queue = deque([source])
    seen = {source}
    while queue:
        layer = []
        for _ in range(len(queue)):
            point = queue.popleft()
            if point in targets:
                layer.append(targets[point])
            for neighbor in edges.get(point, ()):
                if neighbor not in seen:
                    seen.add(neighbor)
                    queue.append(neighbor)
        if layer:
            return layer
    return []
