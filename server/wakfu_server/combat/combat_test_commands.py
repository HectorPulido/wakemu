"""Explicit operator outcomes, settled by the ordinary combat lifecycle."""
from copy import deepcopy


def finish(fight, runtime, *, account_id, character_id, win):
    """Prepare an isolated terminal state without changing decks or memberships."""
    from wakfu_server.combat_shared import Transition

    if type(win) is not bool:
        raise ValueError("Invalid requested combat outcome")
    if fight is None or fight.phase not in ("placement", "active", "finished"):
        raise ValueError("Debes iniciar el combate antes de usar este comando")
    if runtime is None:
        from wakfu_server.combat_abandon import placement_runtime

        runtime = placement_runtime(fight, None)
    actor = fight.actors.get(character_id)
    if (
        actor is None
        or not actor.controlled
        or actor.owner_id != account_id
        or getattr(actor, "pve_withdrawn", False)
    ):
        raise ValueError("El personaje no participa en este combate")
    teams = {
        a.team for a in fight.actors.values() if not getattr(a, "pve_withdrawn", False)
    }
    if teams != {0, 1}:
        raise ValueError("El combate requiere dos equipos")
    candidate, messages = deepcopy((fight, runtime))
    winner = actor.team if win else 1 - actor.team
    if win and getattr(candidate, "rift_wave_state", None) is not None:
        # Administrative victory is a real explicit operator outcome, never
        # evidence that forty survival rounds or unplayed waves were earned.
        candidate.rift_wave_state["outcome"] = "administrative_victory"
        candidate.rift_wave_state["pending_wave"] = None
    for member in candidate.actors.values():
        if member.team != winner and not getattr(member, "pve_withdrawn", False):
            member.hp = 0
    candidate.phase = "finished"
    candidate.winner = winner
    if win and not administrative_victory(
        candidate, account_id=account_id, character_id=character_id
    ):
        candidate._event(
            "administrative_outcome",
            command="!winfight",
            account_id=account_id,
            character_id=character_id,
            winner=winner,
        )
    if fight.phase != "finished" or fight.winner != winner:
        candidate._event("finished", winner=winner)
    messages.fight = candidate
    return Transition(candidate, messages, ())


def administrative_victory(fight, *, account_id, character_id):
    """Recognize the server operator outcome without inventing native deaths."""
    actor = fight.actors.get(character_id)
    if (
        fight.phase != "finished"
        or actor is None
        or not actor.controlled
        or actor.owner_id != account_id
        or getattr(actor, "pve_withdrawn", False)
        or fight.winner != actor.team
    ):
        return False
    return any(
        event.get("kind") == "administrative_outcome"
        and event.get("command") == "!winfight"
        and event.get("account_id") == account_id
        and event.get("character_id") == character_id
        and event.get("winner") == fight.winner
        for event in fight.events
    )


def winning_team_administrative_victory(fight):
    """Recognize the authenticated operator outcome for the winning party."""
    winner = getattr(fight, "winner", None)
    if (
        getattr(fight, "phase", None) != "finished"
        or type(winner) is not int
        or winner not in (0, 1)
    ):
        return False
    outcomes = [
        event for event in fight.events if event.get("kind") == "administrative_outcome"
    ]
    return bool(outcomes) and all(
        event.get("command") == "!winfight"
        and type(event.get("winner")) is int
        and event["winner"] == winner
        and type(event.get("account_id")) is int
        and event["account_id"] > 0
        and type(event.get("character_id")) is int
        and event["character_id"] > 0
        and administrative_victory(
            fight, account_id=event["account_id"], character_id=event["character_id"]
        )
        for event in outcomes
    )
