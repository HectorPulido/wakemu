"""Exclusive native objective alternatives backed by earned achievement flags.

Kokokobana's Red and Yellow replies lead to one confirmation. Each captain
and the corresponding delivery checks its own flag, while the journal lists
both objectives as required. Only the chosen alternative counts. Never mark
a conversation or delivery that did not happen.
"""

from dataclasses import dataclass

from . import conversation


@dataclass(frozen=True)
class Branch:
    reply: int
    achievement: int
    flag: int
    finish: int
    report: int
    delivery: int


_TEAMS = (
    Branch(10827, 4293, 8924, 8925, 8908, 8932),
    Branch(10828, 4292, 8922, 8923, 8927, 8934),
)
_NATIVE = {
    4280: "7f99d28cf638badd4247e6759b6b5fa65be1249135c660b31950b73db4e8dc8a",
    4281: "5470d61bfb6f1ea9e91468838565364878e6d496973a6471f3757a11067b2ac4",
    4292: "017d2b6a37bc185b55a76f11ee40f0adb29dac9650efb11be2b5ba6c45a05360",
    4293: "f3166af320c5e37cc76acf53f1b0c2ae5abd736bd1e1c870c37ce9d1ead56046",
    4294: "2afc8a013d79c24015b34d334e826800d093baf8b9c0698d45f676a85052a324",
}
_ALTERNATIVES = {
    4280: {team.flag: team.report for team in _TEAMS},
    4294: {team.flag: team.delivery for team in _TEAMS},
}


def _verify(definition):
    if conversation._digest(definition) != _NATIVE[definition["d"]]:
        raise ValueError("Unqualified native branch definition")


def required(definition, state, objectives):
    """Keep all mandatory steps and only the selected mutually exclusive step."""
    choices = _ALTERNATIVES.get(definition["d"])
    if choices is None:
        return set(objectives)
    _verify(definition)
    earned = set(state["objectives"])
    selected = choices.keys() & earned
    if (
        not selected
        and definition["d"] == 4280
        and not earned.intersection(choices.values())
    ):
        return set(objectives)  # Before the team decision.
    if len(selected) != 1:
        raise ValueError("Expected one earned native branch")
    excluded = {step for flag, step in choices.items() if flag not in selected}
    if excluded & earned:
        raise ValueError("Conflicting native branch objectives")
    return set(objectives) - excluded


def dependency_gate(definition, objective):
    """Require the matching captain, never a bare OR between two reports."""
    if (definition["d"], objective["d"]) != (4280, 8909):
        return objective["ckc"]
    _verify(definition)
    return " or ".join(
        f"(IsAchievementObjectiveComplete({team.flag}) and "
        f"IsAchievementObjectiveComplete({team.report}) and "
        f"IsAchievementObjectiveComplete({team.delivery}) and "
        f"not IsAchievementObjectiveComplete({other.flag}))"
        for team, other in (_TEAMS, _TEAMS[::-1])
    )


def apply_team_choice(db, store, character, session, definition, fact, planned, now_ms):
    """Extend the same authenticated terminal reply and its one-time receipt."""
    from . import earned_achievement_links, mission_toolkit

    _verify(definition)
    after, intents, objectives, completed = planned
    endpoint = tuple(
        fact[k] for k in ("reference_id", "action_id", "node_id", "choice_id")
    )
    if character["map_id"] != 1135 or character["instance_id"] != 0:
        raise ValueError("Kokokobana requires the original public actors")
    if definition["d"] == 4281:
        reply = session.previous_choice_id
        if (
            endpoint != (4861, 1046, 4427, 10830)
            or completed != [4281]
            or 4280 not in after["running"]
            or 8906 not in after["objectives"]
            or session.graph.get((4426, reply)) != 4427
            or any(t.flag in after["objectives"] for t in _TEAMS)
        ):
            raise ValueError("Missing confirmed Kokokobana choice")
        choices = [t for t in _TEAMS if t.reply == reply]
    else:
        if (
            endpoint != (4746, 986, 4444, 10852)
            or completed != [4280]
            or not {4281, 4294} <= set(after["completed"])
        ):
            raise ValueError("Missing completed Kokokobana contract")
        choices = [t for t in _TEAMS if t.flag in after["objectives"]]
    if len(choices) != 1 or any(t.achievement in after["completed"] for t in _TEAMS):
        raise ValueError("Conflicting Kokokobana teams")
    team = choices[0]
    achievement = team.achievement
    native = mission_toolkit._native_definitions(
        db, {achievement}, mission_toolkit._revision(db)
    )
    _verify(native[achievement])
    step = team.flag if definition["d"] == 4281 else team.finish
    updated, rewards, earned, finished = earned_achievement_links.plan(
        after,
        native[achievement],
        step,
        character=character,
        store=store,
        now_ms=now_ms,
    )
    if earned != [step] or finished != ([] if step == team.flag else [achievement]):
        raise ValueError("Kokokobana achievement differs from the chosen team")
    fact.update(team_choice=team.reply, team_objective=step)
    return updated, intents + rewards, objectives + earned, completed + finished
