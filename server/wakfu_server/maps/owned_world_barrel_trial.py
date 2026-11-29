"""Original barrel pushing on accepted movement in an owner-only scene."""

from hashlib import sha256
import json


SCHEMA = "owned-world-barrel-trial-v1"


def validate(config):
    if not isinstance(config, dict) or config.get("schema") != SCHEMA:
        raise ValueError("Invalid barrel puzzle declaration")
    cells, edges = config.get("cells"), config.get("edges")
    start, barrels, goals = (config.get(key) for key in ("start", "barrels", "goals"))

    def point(cell):
        return (
            isinstance(cell, list)
            and len(cell) == 3
            and all(type(axis) is int for axis in cell)
        )

    if (
        not isinstance(cells, list)
        or not 4 <= len(cells) <= 64
        or any(not point(cell) for cell in cells)
        or len(set(map(tuple, cells))) != len(cells)
        or len({cell[2] for cell in cells}) != 1
        or start not in cells
        or not isinstance(barrels, list)
        or not 2 <= len(barrels) < len(cells)
        or not isinstance(goals, list)
        or len(goals) != len(barrels)
        or any(cell not in cells for cell in barrels + goals)
        or len(set(map(tuple, barrels))) != len(barrels)
        or len(set(map(tuple, goals))) != len(goals)
        or start in barrels
        or set(map(tuple, barrels)) == set(map(tuple, goals))
        or not isinstance(edges, list)
        or not edges
        or any(
            not isinstance(edge, list)
            or len(edge) != 2
            or any(cell not in cells for cell in edge)
            or sum(abs(a - b) for a, b in zip(*edge)) != 1
            for edge in edges
        )
        or len({tuple(map(tuple, edge)) for edge in edges}) != len(edges)
    ):
        raise ValueError("Barrel puzzle needs a finite flat board and distinct goals")


def _digest(config):
    return sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def begin(config, position, *, attempt=1):
    if list(position) != config["start"]:
        raise ValueError("Start the barrel challenge on its marked tile")
    return dict(
        schema=SCHEMA,
        profile_sha256=_digest(config),
        position=list(position),
        barrels=[list(barrel) for barrel in config["barrels"]],
        attempt=attempt,
        stage="active",
    )


def advance(config, state, event):
    if state.get("schema") != SCHEMA or state.get("profile_sha256") != _digest(config):
        raise ValueError("Barrel state differs from its pinned board")
    if state["stage"] != "active":
        return dict(state=state, events=[])
    if event.get("kind") != "move" or event.get("from") != state["position"]:
        raise ValueError("Barrels require the accepted contiguous walking path")
    origin, target = event["from"], event["to"]
    if target not in config["cells"]:
        return dict(
            state={**state, "stage": "declined"}, events=[dict(kind="declined")]
        )
    if [origin, target] not in config["edges"]:
        return dict(
            state={**state, "stage": "failed", "reason": "diagonal"},
            events=[dict(kind="failed")],
        )
    barrels = [list(barrel) for barrel in state["barrels"]]
    events = []
    if target in barrels:
        destination = [2 * after - before for before, after in zip(origin, target)]
        if [target, destination] not in config["edges"] or destination in barrels:
            return dict(
                state={**state, "stage": "failed", "reason": "blocked"},
                events=[dict(kind="failed")],
            )
        barrels[barrels.index(target)] = destination
        events.append(dict(kind="barrel_pushed", origin=target, target=destination))
    success = set(map(tuple, barrels)) == set(map(tuple, config["goals"]))
    if success:
        events.append(dict(kind="success"))
    return dict(
        state={
            **state,
            "position": target,
            "barrels": barrels,
            "stage": "success" if success else "active",
        },
        events=events,
    )


def feedback(config, state):
    stage = state["stage"]
    if stage == "success":
        return "All barrels are on their marks. Leave through the reserve entrance."
    if stage == "declined":
        return "Barrel attempt cancelled. Return to the starting tile to reset."
    if stage == "failed":
        return {
            "diagonal": "Move one cardinal square at a time. Return to the starting tile to reset.",
            "blocked": "That barrel cannot move into the next square. Return to the starting tile to reset.",
        }[state["reason"]]
    cells, boxes, goals = (
        {tuple(p) for p in points}
        for points in (config["cells"], state["barrels"], config["goals"])
    )
    x_values = range(min(p[0] for p in cells), max(p[0] for p in cells) + 1)
    y_values = range(min(p[1] for p in cells), max(p[1] for p in cells) + 1)
    z = state["position"][2]
    labels = {cell: "." for cell in cells}
    labels.update({cell: "O" for cell in goals})
    labels.update({cell: "*" if cell in goals else "B" for cell in boxes})
    labels[tuple(state["position"])] = "@"
    rows = [" ".join(labels.get((x, y, z), "#") for x in x_values) for y in y_values]
    return (
        "Barrels: " + " / ".join(rows) + " (@ you, B barrel, O mark, * placed, # wall)"
    )
