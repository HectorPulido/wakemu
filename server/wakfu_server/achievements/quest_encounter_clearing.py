"""Guide an owner from a noncombat clue to a reachable public encounter."""

from wakfu_server.actor_approach import approach_path


def validate(row):
    clearing = row["encounter_clearing"]
    if (
        not isinstance(clearing, dict)
        or set(clearing) != {"position", "instructions", "evidence"}
        or not isinstance(clearing["position"], list)
        or len(clearing["position"]) != 3
        or any(type(axis) is not int for axis in clearing["position"])
        or not isinstance(clearing["instructions"], str)
        or not clearing["instructions"].strip()
        or not clearing["evidence"]
        or row["mode"] != "encounter"
        or row["source"]["type"] != "GenericActivableInteractiveElement"
        or row.get("owned_dungeon") is not None
        or not row["approaches"]
        or not row.get("scenario")
        or row["scenario"].get("opening") is not None
    ):
        raise ValueError("Invalid public quest encounter clearing")


def origin(geometry, row, point):
    """Keep both the original interaction and the walk to the fight physical."""
    point = tuple(point)
    if (
        geometry.map_id != row["source"]["map_id"]
        or list(point) not in row["approaches"]
    ):
        raise ValueError("Quest clearing requires the original interaction floor")
    target = tuple(row["encounter_clearing"]["position"])
    approach_path(geometry, point, lambda cell: cell == target)
    approach_path(geometry, target, lambda cell: cell == point)
    return target


def announce(row, result):
    from wakfu_server.ecology_feedback import information

    target = result["target"]
    instruction = row["encounter_clearing"]["instructions"]
    result["manual_attack"] = True
    result["packets"].append(
        information(f"{instruction} Look near ({target['x']}, {target['y']}).")
    )
