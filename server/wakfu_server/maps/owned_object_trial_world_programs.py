"""Movement-driven programs within the normal owned object trial transaction."""

from copy import deepcopy
from functools import partial

from wakfu_server import (
    owned_world_barrel_trial,
    owned_world_resource_trial,
    owned_world_tile_trial,
)

KINDS = {
    "barrel_push",
    "sliding_tiles",
    "resource_course",
    "light_course",
    "stealth_course",
    "safe_course",
}


def validate(trial, sources):
    if trial["kind"] == "safe_course":
        from wakfu_server import owned_world_safe_course

        return owned_world_safe_course.validate(trial, sources)
    if trial["kind"] == "light_course":
        from wakfu_server import owned_world_light_program

        return owned_world_light_program.validate(trial, sources)
    if trial["kind"] == "stealth_course":
        from wakfu_server import owned_world_stealth_program

        return owned_world_stealth_program.validate(trial)
    program = trial.get("program")
    floor_programs = {
        "sliding_tiles": owned_world_tile_trial,
        "barrel_push": owned_world_barrel_trial,
    }
    if trial["kind"] in floor_programs:
        floor_programs[trial["kind"]].validate(program)
        if trial.get("sources", []):
            raise ValueError("Floor puzzles begin from the marked walking tile")
    else:
        owned_world_resource_trial.validate(program)
        if program["tick_boundary"] != "move":
            raise ValueError(
                "World resource trial requires the accepted-movement turn producer"
            )
        if (
            trial.get("sources") != [program["chest_source_id"]]
            or program["chest_source_id"] not in sources
        ):
            raise ValueError("Resource course requires its original qualified chest")


def advance(trial, current, event):
    """Consume the accepted native movement path, never a requested endpoint."""
    if trial["kind"] == "safe_course":
        from wakfu_server import owned_world_safe_course

        return owned_world_safe_course.advance(trial, current, event)
    if trial["kind"] in {"light_course", "stealth_course"}:
        from wakfu_server import owned_world_light_program, owned_world_stealth_program

        module = (
            owned_world_light_program
            if trial["kind"] == "light_course"
            else owned_world_stealth_program
        )
        return module.advance(trial, current, event)
    config = trial["program"]
    module = {
        "sliding_tiles": owned_world_tile_trial,
        "barrel_push": owned_world_barrel_trial,
        "resource_course": owned_world_resource_trial,
    }[trial["kind"]]
    before = deepcopy(current)
    after = deepcopy(current)
    program = after.get("program")
    begin = success = failure = False
    events = []
    if event["kind"] == "movement":
        cells = event.get("cells")
        if not isinstance(cells, list) or not cells:
            raise ValueError("World trial requires its actual accepted path")
        if trial["kind"] == "resource_course":
            start_program, advance_program = (
                owned_world_resource_trial.movement_actions(config)
            )
        else:
            start_program = partial(module.begin, config)
            advance_program = partial(module.advance, config)
        if (
            trial["kind"] in {"resource_course", "sliding_tiles"}
            and program is not None
            and program.get("stage") in {"active", "outward", "chest", "return"}
            and program["position"] != list(cells[0])
        ):
            # An interrupted walk can leave the committed character and the
            # last puzzle receipt apart. Never join them with invented steps.
            program = advance_program(program, dict(kind="decline"))["state"]
            after["program"] = program
        if program is None or program.get("stage") in {"failed", "declined"}:
            start = (
                config["cells"][config["initial"].index(0)]
                if trial["kind"] == "sliding_tiles"
                else config["start"]
            )
            starting = next(
                (index for index, cell in enumerate(cells) if list(cell) == start), None
            )
            if starting is None:
                return dict(
                    state=after,
                    changed=after != before,
                    begin=False,
                    success=False,
                    failure=False,
                    events=[],
                )
            cells = cells[starting:]
            program = start_program(
                cells[0],
                attempt=1 if program is None else program["attempt"] + 1,
            )
            begin = True
        for origin, target in zip(cells, cells[1:]):
            if origin == target:
                continue
            if trial["kind"] == "sliding_tiles":
                # Navigation may accept a diagonal across a clear corner.
                # It is one walk, never two invented tile swaps.
                diagonal = all(abs(target[i] - origin[i]) == 1 for i in (0, 1))
                if diagonal or list(target) not in config["cells"]:
                    if begin and diagonal:
                        # A through-walk crossed the starting square. Do not
                        # open the tutorial or persist a partial permutation.
                        return dict(
                            state=before,
                            changed=False,
                            begin=False,
                            success=False,
                            failure=False,
                            events=[],
                        )
                    result = advance_program(program, dict(kind="decline"))
                    program = result["state"]
                    events.extend(result["events"])
                    break
            result = advance_program(
                program,
                dict(kind="move", **{"from": list(origin), "to": list(target)}),
            )
            program = result["state"]
            events.extend(result["events"])
            if program["stage"] in {"success", "failed", "declined"}:
                break
    elif trial["kind"] == "resource_course" and program is not None:
        if event.get("source_id") != config["chest_source_id"]:
            return dict(
                state=after,
                changed=False,
                begin=False,
                success=False,
                failure=False,
                events=[],
            )
        result = module.advance(
            config, program, dict(kind="chest", source_id=event["source_id"])
        )
        program = result["state"]
        events.extend(result["events"])
    if program is not None:
        after["program"] = program
        success = program["stage"] == "success"
        failure = program["stage"] == "failed"
    return dict(
        state=after,
        changed=after != before,
        begin=begin,
        success=success,
        failure=failure,
        events=events,
    )


def _sword_board(config, program):
    """Show the saved permutation and only the available on-screen moves."""
    if program["stage"] == "declined":
        return "You left the board.\nStep onto the empty corner to try again."

    tiles = program["tiles"]
    labels = ["--" if tile == 0 else f"{tile:02d}" for tile in tiles]
    width = config["display_width"]
    lines = [f'Move {program["moves"]}   You = --   Goal 01 to 15']
    lines.extend("  ".join(labels[i : i + width]) for i in range(0, len(labels), width))
    if program["stage"] == "active":
        lines[1] += "    Rows go down-right"
        lines[2] += "    Next row down-left"
        blank = tiles.index(0)
        x, y, _ = config["cells"][blank]
        neighbors = {}
        for origin, target in config["edges"]:
            if origin == blank:
                tx, ty, _ = config["cells"][target]
                neighbors[tx - x, ty - y] = labels[target]
        for pair in (
            (((-1, 0), "Upper left"), ((0, -1), "Upper right")),
            (((0, 1), "Lower left"), ((1, 0), "Lower right")),
        ):
            moves = [
                f"{name} {neighbors[delta]}"
                for delta, name in pair
                if delta in neighbors
            ]
            if moves:
                lines.append("    ".join(moves))
    return "\n".join(lines)


def feedback(trial, current, *, map_id=None, events=()):
    """Use the existing native information delivery for authoritative progress."""
    if trial["kind"] == "safe_course":
        from wakfu_server import owned_world_safe_course

        return owned_world_safe_course.feedback(trial, current)
    if trial["kind"] == "stealth_course":
        from wakfu_server import owned_world_stealth_program

        return owned_world_stealth_program.feedback(trial, current, events=events)
    if trial["kind"] == "light_course":
        from wakfu_server import owned_world_light_program

        return owned_world_light_program.feedback(trial, current)
    program = current.get("program")
    if program is None:
        return []
    if trial["kind"] == "barrel_push":
        return [
            dict(
                kind="information",
                text=owned_world_barrel_trial.feedback(trial["program"], program),
            )
        ]
    if trial["kind"] == "resource_course":
        instruction = {
            "outward": "Reach the chest",
            "chest": "Open the chest",
            "return": "Return to the entrance",
            "success": "Course complete",
            "failed": "Oxygen exhausted",
            "declined": "Path interrupted. Return to the entrance to try again",
        }[program["stage"]]
        text = f'Oxygen: {program["resource"]}/{trial["program"]["capacity"]}. {instruction}.'
    elif (
        map_id == 1025
        and trial["kind"] == "sliding_tiles"
        and trial["id"] == "sword-sliding-tiles"
        and trial["program"].get("display_width") == 4
        and len(program["tiles"]) == 16
    ):
        text = _sword_board(trial["program"], program)
    else:
        labels = ["_" if value == 0 else str(value) for value in program["tiles"]]
        width = trial["program"].get("display_width", 4)
        text = "Tiles: " + " / ".join(
            " ".join(labels[index : index + width])
            for index in range(0, len(labels), width)
        )
    return [dict(kind="information", text=text)]
