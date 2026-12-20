"""Native bEk/aNE destinations for free, unconditional world teleporters.

This resolves data, not an execution transaction. The caller validates proximity
against its authoritative interaction/path state and commits the destination.
Unsupported criteria, item/kama costs and special instances remain explicit.
"""

from wakfu_server import native_catalog as protocol_catalog
from .paths import DATA_ROOT
import json
import struct
from pathlib import Path

_CATALOG = protocol_catalog.load(DATA_ROOT / "native-generic-teleporters.json")
_SOURCES = {(row["map_id"], row["id"]): row for row in _CATALOG}


def _correct_peak_exit(sources):
    # This entry encodes a flat z=0 despite the installed Summit column
    # offering exactly one usable altitude at z=20. Retain the native source,
    # horizontal coordinates, direction and free public destination.
    key = (1303, 32886)
    source = sources.get(key)
    if source is None or len(source["destinations"]) != 1:
        return
    target = source["destinations"][0]
    if (
        source["definition_id"] == 4156
        and (
            target["destination_id"],
            target["map_id"],
            target["x"],
            target["y"],
            target["z"],
        )
        == (4438, 1124, 0, 0, 0)
        and target["arrival_heights"] == [20]
        and target["native_altitude_walkable"] is False
        and not target["criterion"]
        and target["cyZ"] < 0
        and not (target["cyW"] or target["cyX"])
    ):
        sources[key] = {
            **source,
            "destinations": [{**target, "z": 20, "native_altitude_walkable": True}],
        }


def _correct_misty_temple_approach(sources):
    # Original source 34960 sits on a blocked Sm6 center (bLD=-1).
    # Native object 35163 shares its center and declares this exact south
    # approach at the same height. Keep the original public destination.
    key = (1416, 34960)
    source = sources.get(key)
    if source is None or len(source["destinations"]) != 1:
        return
    target = source["destinations"][0]
    if (
        source["definition_id"] == 4388
        and (source["x"], source["y"], source["z"]) == (-10, -20, -8)
        and (source["approach_mask"], source["approach_orientation"]) == (0, 7)
        and not source["approach_positions"]
        and (
            target["destination_id"],
            target["map_id"],
            target["x"],
            target["y"],
            target["z"],
        )
        == (4679, 1417, 0, 0, 0)
        and target["native_altitude_walkable"] is True
        and target["cyZ"] == -1
        and not (target["criterion"] or target["cyW"] or target["cyX"])
    ):
        sources[key] = {
            **source,
            "approach_mask": 2,
            "approach_blocks_center": True,
            "approach_positions": [{"x": -10, "y": -19, "z": -8}],
        }


def _correct_neo_hq_return(sources):
    # The native return from the Neo HQ lands on a disconnected 1461 stub
    # (-2,0,0). Land beside its only outgoing HQ door, where the installed
    # directed graph has the one-step walk (-3,-3,-8) -> (-2,-3,-8).
    key = (1464, 35322)
    source = sources.get(key)
    if source is None or len(source["destinations"]) != 1:
        return
    target = source["destinations"][0]
    if (
        source["definition_id"] == 4446
        and (source["x"], source["y"], source["z"]) == (1.0, -6.0, 0.0)
        and (
            target["destination_id"],
            target["map_id"],
            target["x"],
            target["y"],
            target["z"],
        )
        == (4742, 1461, -2, 0, 0)
        and not target["criterion"]
        and target["cyZ"] < 0
        and not (target["cyW"] or target["cyX"])
    ):
        sources[key] = {
            **source,
            "destinations": [
                {
                    **target,
                    "x": -3,
                    "y": -3,
                    "z": -8,
                    "arrival_heights": [-8],
                    "native_altitude_walkable": True,
                }
            ],
        }


_correct_peak_exit(_SOURCES)
_correct_misty_temple_approach(_SOURCES)
_correct_neo_hq_return(_SOURCES)
# Bootstrap enumerates the catalog while interaction resolves by source ID.
# Both paths must publish the same effective source and endpoint.
_CATALOG = [_SOURCES[row["map_id"], row["id"]] for row in _CATALOG]
_WALK_ON_SOURCES = frozenset(
    (row["map_id"], row["x"], row["y"], row["z"])
    for row in _CATALOG
    if row.get("approach_mask") == 0
)


def portal_return_cell(map_id, position):
    """Keep returning players off automatic portals and on connected terrain."""
    origin = tuple(position)
    if (map_id, *origin) not in _WALK_ON_SOURCES:
        return origin
    from wakfu_server.combat_geometry import published_geometry

    geometry = published_geometry(map_id)
    for cell in geometry.outgoing.get(origin, ()):
        if cell not in geometry.incoming.get(origin, ()):
            continue
        if (map_id, *cell) in _WALK_ON_SOURCES:
            continue
        if any(
            (map_id, *other) not in _WALK_ON_SOURCES
            for other in geometry.outgoing.get(cell, ())
        ):
            return cell
    raise ValueError("No connected landing beside the automatic entry portal")


def resolve(
    character,
    body,
    *,
    source_allowed,
    criterion_evaluator=None,
    allow_item_payment=False
):
    """Resolve cpJ12296; source_allowed(character,source) is mandatory.

    No arbitrary interaction radius is introduced here. The callback must check
    owned authoritative proximity/approach state before any travel is committed.
    """
    if len(body) != 17:
        raise ValueError("Invalid native teleporter request length")
    identity, destination_id, flag, mode = struct.unpack(">qiBi", body)
    if flag != 0 or mode != 2 or character.get("instance_id", 0) != 0:
        raise ValueError("Unsupported native teleporter mode or instance")
    source = _SOURCES.get((character["map_id"], identity))
    if source is None:
        raise ValueError("Unknown native teleporter in current map")
    if not source_allowed(character, dict(source)):
        raise ValueError("Authoritative source interaction not allowed")
    destination = next(
        (d for d in source["destinations"] if d["destination_id"] == destination_id),
        None,
    )
    if destination is None:
        raise ValueError("Unknown native teleporter destination")
    from wakfu_server import exploration_secrets, exploration_transport, travel_mists

    # Unlock only reviewed exploration travel; retain the immutable catalog so
    # unrelated story transports keep their native access rules and prices.
    mist = travel_mists.recognizes(source)
    mission_free = mist or exploration_transport.projected_access(source, character)
    criterion = "" if mission_free else destination["criterion"]
    item_price = 0 if mist else destination["cyW"]
    if item_price > 0 and exploration_secrets.projected_transport_access(
        character, destination["item_reference"], item_price
    ):
        item_price = 0
    if criterion.strip():
        if criterion_evaluator is None:
            raise ValueError("Unsupported native teleporter access criterion")
        if criterion_evaluator(criterion, character, destination["map_id"]) is not True:
            raise ValueError("Native teleporter access criterion is not met")
    if item_price > 0 and destination["item_reference"] > 0:
        if allow_item_payment is not True:
            raise ValueError("Native teleporter requires item transaction")
    if destination["cyX"] != 0:
        raise ValueError("Native teleporter requires kama transaction")
    # cvd/cyY map to flF.gev/gew: cXI.bxQ uses them only to hide
    # menu entries when criteria/dungeon checks fail. cof/cnb has no
    # observed caller and must not be invented as an instance flag.
    if destination["cyZ"] >= 0:
        raise ValueError("Unsupported native special teleporter context")
    if not destination["native_altitude_walkable"]:
        raise ValueError("Native destination altitude is not verified walkable")
    result = {
        "source_map": source["map_id"],
        "interactive_element_id": identity,
        "destination_id": destination_id,
        "source_position": {axis: int(source[axis]) for axis in ("x", "y", "z")},
        "destination": {
            **{axis: destination[axis] for axis in ("map_id", "x", "y", "z")},
            "instance_id": 0,
        },
        "direction": destination["direction"],
        "native_definition_id": source["definition_id"],
        "criterion": criterion,
    }
    if item_price > 0 and destination["item_reference"] > 0:
        result["item_payment"] = dict(
            reference=destination["item_reference"], quantity=item_price
        )
    return result


def source(map_id, identity):
    row = _SOURCES.get((map_id, identity))
    return (
        None
        if row is None
        else {**row, "destinations": [dict(d) for d in row["destinations"]]}
    )
