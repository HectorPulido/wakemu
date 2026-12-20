"""Source-qualified world stealth adapter for the existing owned trial reducer.

Each accepted native cell is an explicitly reviewed world turn. Original
cinematic wall-clock patrols remain provenance; they are not combat timing.
The native13130 Attack action, at an actual declared rear floor, produces a
rear strike. No dialogue, client victory flag or ordinary fight is involved.
"""

from copy import deepcopy

from wakfu_server import owned_world_stealth_trial as stealth


def validate(trial):
    config = trial["program"]
    stealth.validate(config)
    if (
        config.get("world_turn_policy") != "accepted_cell"
        or type(config.get("map_id")) is not int
        or config["map_id"] <= 0
        or not config.get("reviewed_reconstruction")
        or trial.get("sources", [])
        or any(
            type(guard.get("reference")) is not int
            or guard["reference"] <= 0
            or type(guard.get("level")) is not int
            or guard["level"] <= 0
            or not isinstance(guard.get("native_profile_sha256"), str)
            or len(guard["native_profile_sha256"]) != 64
            for guard in config["guards"]
        )
    ):
        raise ValueError(
            "World stealth requires its reviewed movement/action/native actor declaration"
        )
    return config


def advance(trial, current, event):
    config = validate(trial)
    before = deepcopy(current)
    after = deepcopy(current)
    program = after.get("program")
    begin = False
    events = []
    if event["kind"] == "movement":
        cells = event.get("cells")
        if not isinstance(cells, list) or not cells:
            raise ValueError("World stealth requires the actual accepted path")
        if program is None or program.get("stage") in {"failed", "declined"}:
            starting = next(
                (
                    index
                    for index, point in enumerate(cells)
                    if list(point) == config["start"]
                ),
                None,
            )
            if starting is None:
                return dict(
                    state=after,
                    changed=False,
                    begin=False,
                    success=False,
                    failure=False,
                    events=[],
                )
            cells = cells[starting:]
            program = stealth.begin(
                config,
                cells[0],
                attempt=1 if program is None else program["attempt"] + 1,
            )
            begin = True
        for origin, target in zip(cells, cells[1:]):
            if list(origin) == list(target):
                continue
            result = stealth.advance(
                config,
                program,
                dict(kind="movement", cells=[list(origin), list(target)]),
            )
            program = result["state"]
            events.extend(result["events"])
            if program["stage"] != "active":
                break
            result = stealth.advance(config, program, dict(kind="turn"))
            program = result["state"]
            events.extend(result["events"])
            if program["stage"] != "active":
                break
    elif event["kind"] == "stealth_attack":
        if program is None:
            raise ValueError("Stealth strike requires an active physical attempt")
        result = stealth.advance(
            config, program, dict(kind="rear_strike", guard_id=event["guard_id"])
        )
        program = result["state"]
        events.extend(result["events"])
    if program is not None:
        after["program"] = program
    return dict(
        state=after,
        changed=after != before,
        begin=begin,
        success=program is not None and program["stage"] == "success",
        failure=program is not None and program["stage"] == "failed",
        events=events,
    )


def feedback(trial, current, *, events=()):
    """Report one immediate decision or outcome, never the entire patrol."""
    program = current.get("program")
    if not program or program["stage"] in {"success", "declined"}:
        # The signed success effects already include exit instructions.
        return []
    config = trial["program"]
    last = events[-1] if events else {}
    if program["stage"] == "failed":
        text = {
            "vision": "Spotted! Avoid the two tiles ahead of each guard and the flanks of the second tile.",
            "proximity": "Detected! Keep at least three tiles between you and the guard on the next patrol step.",
            "nearby_guard_alert": "Alarm raised! Only take down a guard when the others are at least three tiles away.",
        }.get(
            last.get("reason"), "The guards detected you. Try again from the entrance."
        )
    elif last.get("kind") == "guard_neutralized":
        text = "Guard neutralized."
    elif last.get("kind") == "rear_hit":
        text = f'Rear strike {last["hits"]}/{config["rear_hits"]}. If the guard is alone, attack again without moving.'
    else:
        # Only the final pose is actionable after a multi-cell walk.
        text = None
        for guard in config["guards"]:
            status = program["guards"][str(guard["id"])]
            if status["hits"] >= config["rear_hits"] or status["suspicion"] != 1:
                continue
            pose = guard["patrol"][status["patrol_index"]]
            x, y, _ = pose["position"]
            if pose["rear_cell"] == program["position"]:
                text = f"You are behind the guard at ({x}, {y}). Only attack if the guard is alone."
                break
            text = f"Guard at ({x}, {y}) is suspicious. Move away on your next step."
        if text is None:
            return []
    return [dict(kind="information", text=text)]
