"""Settle Bay Toven's trial from an owned, qualified Morfor final."""

from wakfu_server import dungeon_difficulty
from wakfu_server.combat_test_commands import winning_team_administrative_victory

from . import mission_toolkit
from .ogrest_wrath_dungeons import _final, _qualified

EVENT_KIND = "ouginak_qualified_dungeon_completed"
DUNGEON_ID = 89
MAP_ID = 901
BOSS_REFERENCE = 3216


def settle(db, store, character, fight, event, before):
    """Check the frozen dungeon difficulty and the actual winning participant."""
    if (
        event["completed_dungeon_id"] != DUNGEON_ID
        or 3881 not in before["running"]
        or 8231 not in before["objectives"]
        or 8232 in before["objectives"]
        or character["map_id"] != MAP_ID
        or character.get("instance_id", 0) <= 0
        or fight.id != event["fight_id"]
        or fight.phase != "finished"
        or type(fight.winner) is not int
        or fight.winner not in (0, 1)
        or event["original_breeds"].count(BOSS_REFERENCE) != 1
    ):
        return []
    actor = fight.actors.get(character["id"])
    if (
        actor is None
        or actor.controlled is not True
        or actor.owner_id != character["account_id"]
        or actor.team != fight.winner
        or getattr(actor, "pve_withdrawn", False)
        or type(actor.effective_level) is not int
        or not 1 <= actor.effective_level <= 35
    ):
        return []
    if any(row.get("kind") == "administrative_outcome" for row in fight.events):
        if not winning_team_administrative_victory(fight):
            return []

    final = _final(db, character, fight.id, DUNGEON_ID)
    if final is None or not _qualified(
        final,
        dungeon_difficulty.definition(db, DUNGEON_ID),
        actor.effective_level,
        2,
    ):
        return []
    return mission_toolkit.settle(
        db,
        store,
        character,
        token=f"fight:{fight.id}",
        kind=EVENT_KIND,
        reference=DUNGEON_ID,
    )
