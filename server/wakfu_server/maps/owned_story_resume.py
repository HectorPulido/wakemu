"""Project already earned story objectives into a newly created visit."""

from wakfu_server.dungeon_achievement_authority import queries_from_snapshot


def declaration(selected):
    if selected is None or "resume_objectives" not in selected:
        return {}
    source = selected["resume_objectives"]
    if type(source) is not dict or not source:
        raise ValueError("Owned story resumption requires explicit earned objectives")
    steps = {step["id"]: step for step in selected["steps"]}
    for objective, projected in source.items():
        if (
            type(objective) is not str
            or not objective.isascii()
            or not objective.isdecimal()
            or not 0 < int(objective) < 2**31
            or str(int(objective)) != objective
            or type(projected) is not list
            or not projected
            or any(type(name) is not str or name not in steps for name in projected)
            or len(set(projected)) != len(projected)
        ):
            raise ValueError("Invalid owned story resumption objective")
        proven = next(
            (
                name
                for name in projected
                if any(
                    effect["kind"] == "quest_objective"
                    and effect["objective_id"] == int(objective)
                    for effect in steps[name]["effects"]
                )
            ),
            None,
        )
        if proven is None:
            raise ValueError("Earned objective does not prove its restored story step")
        ancestors, pending = {proven}, [proven]
        while pending:
            for before in set(steps[pending.pop()]["requires"]) - ancestors:
                ancestors.add(before)
                pending.append(before)
        if any(
            name not in ancestors or steps[name]["kind"] == "world_ready"
            for name in projected
        ):
            raise ValueError(
                "Owned resumption would restore an unrelated current visit step"
            )
    return source


def earned_steps(db, selected, character_id):
    """Read journal authority, without creating old visit or fight receipts."""
    rules = declaration(selected)
    if not rules:
        return set()
    row = db.execute(
        "SELECT snapshot FROM character_achievement_authority WHERE character_id=%s",
        (character_id,),
    ).fetchone()
    if row is None:
        raise ValueError("Owned story resumption lacks its original owner's journal")
    earned = queries_from_snapshot(row["snapshot"])["IsAchievementObjectiveComplete"]
    return {
        name
        for objective, names in rules.items()
        if earned(int(objective))
        for name in names
    }


def first_room(db, selected, members, room_count):
    """Start new runs at the first room without journal-proven victory."""
    if selected is None or "resume_objectives" not in selected:
        return 1
    if (
        type(members) not in (tuple, list)
        or len(members) != 1
        or type(members[0]) is not int
        or members[0] <= 0
        or type(room_count) is not int
        or room_count < 1
    ):
        raise ValueError("Owned story resumption requires one newly admitted owner")
    steps = earned_steps(db, selected, members[0])
    victories = {
        step["reference"]
        for step in selected["steps"]
        if step["id"] in steps and step["kind"] == "room_victory"
    }
    return next(
        (room for room in range(1, room_count) if room not in victories), room_count
    )
