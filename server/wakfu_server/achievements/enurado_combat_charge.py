"""Settle the Enurado I.D.S. charge from level-qualified original defeats."""

from . import mission_toolkit

QUEST = 2000
OBJECTIVE = 4105
LEVELS = range(135, 156)
EVENT_KIND = "graded_monster_defeat"


def qualifying_kills(
    fight, defeated_monsters, *, levels=LEVELS, allow_administrative_win=False
):
    """Count frozen original enemies eliminated by an eligible PvE result.

    The combat achievement adapter already verifies the winning participant,
    original roster and final HP. Ordinary resolution requires a death event.
    Enurado also accepts the authenticated operator outcome for the same roster.
    """
    if getattr(fight, "rift_wave_state", None) is not None:
        return ()
    administrative = any(
        event.get("kind") == "administrative_outcome" for event in fight.events
    )
    if administrative:
        if not allow_administrative_win:
            return ()
        from wakfu_server.combat_test_commands import (
            winning_team_administrative_victory,
        )

        if not winning_team_administrative_victory(fight):
            return ()
    deaths = {
        event.get("actor_id") for event in fight.events if event.get("kind") == "death"
    }
    return tuple(
        monster["id"]
        for monster in defeated_monsters
        if (
            type(monster.get("level")) is int
            and monster["level"] in levels
            and (administrative or monster["id"] in deaths)
            and fight.actors[monster["id"]].effective_level == monster["level"]
        )
    )


def settle(db, store, character, fight, defeated_monsters, before):
    """Apply the reviewed native counter in the authenticated victory transaction."""
    if QUEST not in before["running"] or OBJECTIVE in before["objectives"]:
        return []
    killed = qualifying_kills(fight, defeated_monsters, allow_administrative_win=True)
    if not killed:
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"fight:{fight.id}",
        kind=EVENT_KIND,
        reference=QUEST,
        quantity=len(killed),
    )
