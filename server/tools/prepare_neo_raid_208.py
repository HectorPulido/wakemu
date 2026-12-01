"""Prepare D208 or D209 from original aKU and directed Neo map geometry."""

import argparse
import json
from pathlib import Path

from build_physical_dungeon_configuration import topology_for
from prepare_native_physical_candidates import bind_exits
from wakfu_server import generic_transports, monsters, neo_raid_route, world_static
from wakfu_server.achievements import neo_raid_contracts as neo
from wakfu_server.dungeon_runtime_config import (
    canonical_hash,
    plan_from_configuration,
    prepare_configuration,
    require_monster_admission,
)

# Only the room compositions are authored. Original dungeon membership,
# levels, boss identity, map, physical doors and transport remain immutable.
SOURCES = {
    208: dict(
        map_id=1460,
        exterior=527,
        species=[87, 88, 90, 271, 272, 5792],
        doors=(35285, 35286),
        exits=(35284, 35287),
        return_id=2020,
        rooms=(
            ((87, 2), (88, 1)),
            ((87, 2), (88, 1), (271, 1)),
            ((87, 1), (90, 1), (272, 1), (5792, 1)),
        ),
    ),
    209: dict(
        map_id=1450,
        exterior=1134,
        species=[4755, 4756, 4757, 5793],
        doors=(35271, 35272),
        exits=(35269, 35270),
        return_id=1025,
        rooms=(
            ((4755, 2), (4756, 1)),
            ((4755, 2), (4756, 1), (4757, 1)),
            ((4755, 1), (4756, 1), (4757, 1), (5793, 1)),
        ),
    ),
}


def prepare(native, geometry):
    dungeon = native["d"]
    spec = SOURCES[dungeon]
    raid = neo.BY_DUNGEON[dungeon]
    map_id = spec["map_id"]
    if native["native_class"] != "aKU" or (
        native["aHA"],
        native["arM"],
        native["cno"],
        native["cnn"],
    ) != ([map_id], spec["exterior"], spec["species"], 3):
        raise ValueError("The installed Neo dungeon definition changed")
    if geometry["map_id"] != map_id:
        raise ValueError("Neo dungeon exploration geometry differs from its map")
    route = neo_raid_route.route_document(dungeon)
    _, entry = neo.native_entrance(raid)
    exits = [
        generic_transports.source(map_id, source_id) for source_id in spec["exits"]
    ]
    doors = [row for row in world_static.objects(map_id) if row["type"] == "Door"]
    topology = topology_for(
        geometry,
        doors,
        [entry[k] for k in "xyz"],
        [exits[1][k] for k in "xyz"],
        [],
    )
    if tuple(row["source_id"] for row in topology["physical_doors"]) != spec["doors"]:
        raise ValueError("The installed Neo door chain changed")
    topology["physical_exit_objects"] = bind_exits(topology, route, exits)
    if {
        (r["source_id"], r["room_order"], r["destination_id"])
        for r in topology["physical_exit_objects"]
    } != {
        (spec["exits"][0], 1, spec["return_id"]),
        (spec["exits"][1], 3, spec["return_id"]),
    }:
        raise ValueError("The installed Neo entrance and final exits changed")
    rooms = []
    for order, roster in enumerate(spec["rooms"], 1):
        members = []
        for ref, count in roster:
            if ref not in native["cno"]:
                raise ValueError("Neo dungeon roster left its original species pool")
            monster = monsters.reference(ref)
            members.append(
                dict(
                    ref_id=ref,
                    name=monster["name"],
                    count=count,
                    role="boss" if ref == raid.boss else "monster",
                    native_min_level=monster["min_level"],
                    native_max_level=monster["max_level"],
                    guide_min_level=None,
                    guide_max_level=None,
                )
            )
        rooms.append(dict(order=order, monsters=members, diagnostics=[]))
    plan = dict(
        slug=route["key"],
        source_url="",
        source_sha256=canonical_hash(native),
        document_sha256=canonical_hash(dict(route=route, rooms=rooms)),
        definition_id=route["definition_id"],
        template_id=route["template_id"],
        asset_map_id=route["start_map_id"],
        rooms=rooms,
        diagnostics=[],
        roster_ready=True,
        policy_mode="local_neo_raid_original_species",
        official=False,
        reviewed_official=False,
        boss_references=[raid.boss],
        species_pool_provenance=f"Installed table119 aKU{dungeon}",
    )
    configuration = prepare_configuration(
        plan,
        topology,
        route,
        version=neo_raid_route.VERSION,
        provenance=f"Explicit local encounter composition on installed Neo aKU{dungeon}, original directed geometry and doors",
    )
    plan_from_configuration(configuration)
    return configuration


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dungeon", type=int, choices=tuple(SOURCES), default=208)
    parser.add_argument("--native-dungeons", type=Path, required=True)
    parser.add_argument("--exploration", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    native = next(
        row
        for row in json.loads(arguments.native_dungeons.read_bytes())["definitions"]
        if row["d"] == arguments.dungeon
    )
    configuration = prepare(native, json.loads(arguments.exploration.read_bytes()))
    require_monster_admission(configuration)
    arguments.output.write_text(json.dumps(configuration, indent=2) + "\n")


if __name__ == "__main__":
    main()
